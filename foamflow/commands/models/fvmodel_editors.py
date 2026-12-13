# -*- coding: utf-8 -*-
"""The fvModels editors of the setup dialogs (work package S1-5).

``foamflow/view/setup/models/fvmodel_editor.py`` builds these editors inside
the Multiphase, Species & Combustion, Energy, Turbulence dialogs and the
Multi-Region Coupling page; each host saves them inside its own store
transaction. The editors now hand their values to these commands (a command
called inside an open transaction runs inside it):

``models.fvmodels.get`` / ``models.fvmodels.save``
    one fvModel group (``/models/fvModels/<model_key>``, the leaves of
    ``editor_specs()[group]``), with the rules of the adopted editors: the
    phase change mechanism checks and its structured interface composition,
    the wall boiling and Euler groups' required keywords, the master side of
    inter-region heat transfer.
``models.fvmodels.raw.get`` / ``.raw.save`` / ``.raw.deactivate``
    the raw YAML leaf of RawFvModelsEditor (wallBoilingModels).
``models.fvmodels.per_phase_sources.get`` / ``.save``
    the Per-Phase Sources (expert) group: phaseCombustion, phaseChemistry and
    rawFieldSources of eulerEuler, from the three JSON texts the group shows.
``models.fvmodels.field_sources.save``
    FieldSourcesWidget.save: the rows of the structured field-source table.
``models.fvmodels.additional.get`` / ``.template`` / ``.save``
    the Additional v13 fvModels YAML list.

A refusal raised by a rule is the store's own ``RefusedValue`` (message and
address as the editor raised it), so a host that shows the exception text
shows the same sentence.
"""
from __future__ import annotations

import json
import logging
from xml.sax.saxutils import escape

from ..errors import FieldError, NotFound, ValidationFailed
from . import fvmodels

log = logging.getLogger(__name__)

FV_MODELS_XPATH = fvmodels.FV_MODELS_XPATH

# model key (the element under /models/fvModels) -> (editor_specs group, feature, title)
GROUPS = {
    'vofTurbulenceDamping': ('vof_turbulence', 'vof_turbulence_damping', 'VoF Turbulence Damping'),
    'phaseLimitStabilisation': ('phase_limit', 'phase_limit_stabilisation', 'Phase Limit Stabilisation'),
    'phaseTurbulenceStabilisation': ('phase_turbulence', 'phase_turbulence_stabilisation',
                                     'Phase Turbulence Stabilisation'),
    'phaseChange': ('phase_change', 'phase_change', 'Phase Change (Euler)'),
    'wallBoiling': ('wall_boiling', 'wall_boiling', 'Wall Boiling Model'),
    'reactionDrivenPhaseChange': ('reaction_driven_phase_change', 'phase_change',
                                  'Reaction-Driven Phase Change'),
    'homogeneousCondensation': ('homogeneous_condensation', 'phase_change', 'Homogeneous Condensation'),
    'homogeneousLiquidPhaseSeparation': ('homogeneous_liquid_phase_separation', 'phase_change',
                                         'Homogeneous Liquid Phase Separation'),
    'KochFriedlanderSintering': ('koch_friedlander_sintering', 'phase_change', 'Koch-Friedlander Sintering'),
    'interfaceTurbulenceDamping': ('interface_turbulence_damping', 'phase_turbulence_stabilisation',
                                   'Interface Turbulence Damping'),
    'isotropicDamping': ('isotropic_damping', 'isotropic_damping', 'Isotropic Damping'),
    'waveForcing': ('wave_forcing', 'wave_forcing', 'Wave Forcing'),
    'verticalDamping': ('vertical_damping', 'vertical_damping', 'Vertical Damping'),
    'ouForce': ('ou_force', 'ou_force', 'Stochastic Forcing (OU) — advanced'),
    'zeroDimensionalFixedPressure': ('zero_d', 'zero_d_reactor', '0-D Reactor'),
    'buoyancyEnergy': ('buoyancy_energy', 'buoyancy_energy', 'Buoyancy Energy (buoyancyEnergy)'),
    'viscousHeating': ('viscous_heating', 'viscous_heating', 'Viscous Heating (viscousHeating)'),
    'heatTransfer': ('heat_transfer', 'heat_transfer', 'Heat Transfer to Ambient (heatTransfer)'),
    'zeroDimensionalMassSource': ('zero_d_mass_source', 'zero_d_mass_source', '0-D Mass Source'),
    'xiIgnition': ('xi_ignition', 'xi_ignition', 'Premixed Xi — Ignition'),
    'interRegionHeatTransfer': ('inter_region_heat', 'inter_region_heat_transfer', 'Inter-Region Heat Transfer'),
    'interRegionPorosityForce': ('inter_region_porosity', 'inter_region_porosity_force',
                                 'Inter-Region Porosity Force'),
}

# raw leaf under /models/fvModels -> feature (RawFvModelsEditor)
RAW_LEAVES = {'wallBoilingModels': 'wall_boiling'}

ADDITIONAL_LEAF = 'additionalModels'


# ---------------------------------------------------------------------------- helpers
def _specs(model_key):
    from .fvmodel_specs import editor_specs
    return editor_specs()[GROUPS[model_key][0]]


def _group(model_key):
    if model_key not in GROUPS:
        raise NotFound(f'no fvModel group {model_key!r}', field='model_key', choices=sorted(GROUPS))
    return GROUPS[model_key]


def _refuse(message, xpath):
    """A rule's refusal, raised as the editor raised it (RefusedValue)."""
    from foamflow.coredb.libdb import RefusedValue
    exc = RefusedValue(message, xpath)
    exc.fvmodel_rule = True   # the view tells a rule refusal from a write failure
    raise exc


def _state(db, feature):
    from foamflow.openfoam.feature_availability import FeatureAvailability
    return FeatureAvailability.from_db(db).state(feature)


def _active(db, feature) -> bool:
    from foamflow.openfoam.feature_availability import ApplicabilityState
    return _state(db, feature) is ApplicabilityState.ACTIVE


def _default(spec):
    if spec.kind == 'vector':
        value = spec.default if isinstance(spec.default, (tuple, list)) else (0, 0, 0)
        return [str(c) for c in value]
    if spec.kind == 'combo':
        datas = [v for _l, v in spec.choices]
        return spec.default if spec.default in datas else (datas[0] if datas else '')
    if spec.kind in ('bool', 'bool_yes'):
        return bool(spec.default)
    return str(spec.default)


def shown_values(db, model_key, field_specs=None) -> dict:
    """FvModelEditor.load without widgets: {enabled, <leaf>: shown value}."""
    from dataclasses import replace
    xpath = f'{FV_MODELS_XPATH}/{model_key}'
    try:
        enabled = db.getAttribute(xpath, 'disabled') == 'false'
    except Exception:  # noqa: BLE001 - as the editor
        enabled = False
    configured = db.exists(xpath)
    out = {'enabled': enabled}
    for spec in (field_specs if field_specs is not None else _specs(model_key)):
        path = f'{xpath}/{spec.key}'
        try:
            if spec.kind == 'vector':
                out[spec.key] = [str(c) for c in db.getVector(path)]
            else:
                value = db.getValue(path)
                if spec.kind == 'combo':
                    datas = [v for _l, v in spec.choices]
                    out[spec.key] = value if (value in datas or value not in (None, '')) else (
                        datas[0] if datas else '')
                elif spec.kind in ('bool', 'bool_yes'):
                    out[spec.key] = str(value).lower() in ('true', 'yes', 'on', '1')
                else:
                    out[spec.key] = str(value if value is not None else spec.default)
        except Exception:  # noqa: BLE001 - a missing leaf shows its default
            out[spec.key] = _default(spec)
        if not configured and spec.new_default is not None:
            out[spec.key] = _default(replace(spec, default=spec.new_default))
    return out


def _check_values(model_key, values, field_specs=None):
    """Known leaves of the right kinds (the group's spec table)."""
    if not isinstance(values, dict):
        raise ValidationFailed(errors=[FieldError('values', 'wrong_type', 'an object is expected')])
    kinds = {s.key: s for s in (field_specs if field_specs is not None else _specs(model_key))}
    errors = []
    for key, value in values.items():
        where = f'values.{key}'
        if key == 'enabled':
            if not isinstance(value, bool):
                errors.append(FieldError(where, 'wrong_type', 'a boolean is expected'))
            continue
        spec = kinds.get(key)
        if spec is None:
            errors.append(FieldError(where, 'unknown_field', f'{model_key} has no leaf {key!r}'))
        elif spec.kind == 'vector':
            if not (isinstance(value, list) and len(value) == 3 and all(isinstance(c, str) for c in value)):
                errors.append(FieldError(where, 'wrong_type', 'a list of three texts is expected'))
        elif spec.kind in ('bool', 'bool_yes'):
            if not isinstance(value, bool):
                errors.append(FieldError(where, 'wrong_type', 'a boolean is expected'))
        elif spec.kind == 'combo' and value is None:
            continue   # an empty combo has no data; the editor wrote None as well
        elif not isinstance(value, str):
            # A combo value outside its choices is not refused here: the editor
            # re-saves a stored value it does not list, and the store checks it.
            errors.append(FieldError(where, 'wrong_type', 'a text is expected'))
    if errors:
        raise ValidationFailed(errors=errors)


# ---------------------------------------------------------------------------- rules
HTL = 'heatTransferLimitedPhaseChange'
MDL = 'massDiffusionLimitedPhaseChange'
COEFFICIENT = ('coefficientPhaseChange', 'coefficientMassTransfer')
SATURATION_KEYS = ('A', 'B', 'C', 'coefficients', 'values')


def saturation_problem(v, prefix='saturationTemperature') -> str:
    """'' when the chosen saturation temperature model can be written, else why not."""
    from foamflow.base.saturation_models import SaturationModelError, saturation_temperature_dict
    model = v.get(f'{prefix}/type') or 'constant'
    text = {k: v.get(f'{prefix}/{k}', '') for k in SATURATION_KEYS}
    try:
        saturation_temperature_dict(model, value=v.get(f'{prefix}/value', ''), coeffs=text)
    except SaturationModelError as e:
        return str(e)
    return ''


def impure_phases(phases_text) -> list:
    from foamflow.openfoam.constant.phase_properties_euler import impurePhases
    try:
        return impurePhases(phases_text)
    except Exception:  # an unreadable project must not break the save
        log.exception('phase purity check failed')
        return []


def master_problem(v) -> str:
    """FA-A28-3: the master side of interRegionHeatTransfer needs a heat
    transfer coefficient model and Av or an AoV field."""
    if not v.get('enabled') or not v.get('master'):
        return ''
    missing = []
    if not (v.get('heatTransferCoefficientModel') or ''):
        missing.append('Heat Transfer Coefficient Model')
    if not ((v.get('Av') or '').strip() or (v.get('AoV') or '').strip()):
        missing.append('Av or AoV')
    if not missing:
        return ''
    return 'Inter-Region Heat Transfer: the master side needs {0}.'.format(' and '.join(missing))


# wall boiling: row -> (owner control, choices it is shown for); required keys with the v13 line
WALL_BOILING_ROWS = {
    'phase': ('model', ('phaseSurfaceBoiling',)),
    'alphaCrit': ('partitioningModel', ('Lavieville',)),
    'alphaLiquid0': ('partitioningModel', ('cosine', 'linear')),
    'alphaLiquid1': ('partitioningModel', ('cosine', 'linear')),
    'Cn': ('nucleationSiteModel', ('LemmertChawla', 'KocamustafaogullariIshii')),
    'NRef': ('nucleationSiteModel', ('LemmertChawla',)),
    'deltaTRef': ('nucleationSiteModel', ('LemmertChawla',)),
    'dRef': ('departureDiameterModel', ('TolubinskiKostanchuk',)),
    'dMax': ('departureDiameterModel', ('TolubinskiKostanchuk',)),
    'dMin': ('departureDiameterModel', ('TolubinskiKostanchuk',)),
    'phi': ('departureDiameterModel', ('KocamustafaogullariIshii',)),
    'Cf': ('departureFrequencyModel', ('KocamustafaogullariIshii',)),
    'tolerance': ('model', ('wallBoiling',)),
    'useLiquidTemperatureWallFunction': ('model', ('wallBoiling',)),
    'Prt': ('model', ('wallBoiling',)),
    'bubbleWaitingTimeRatio': ('model', ('wallBoiling',)),
}
WALL_BOILING_REQUIRED = {'alphaCrit': 'Lavieville.C:78', 'alphaLiquid0': 'cosine.C:86 / linear.C:79',
                         'alphaLiquid1': 'cosine.C:87 / linear.C:80',
                         'phi': 'KocamustafaogullariIshiiDepartureDiameter.C:90',
                         'phase': 'phaseSurfaceBoiling.C:261'}


def wall_boiling_shown(v, key) -> bool:
    owner, choices = WALL_BOILING_ROWS[key]
    return v.get(owner) in choices


def wall_boiling_problem(v) -> str:
    """'' when the wall boiling group can be written, else why not (with the v13 line)."""
    for key, where in WALL_BOILING_REQUIRED.items():
        if wall_boiling_shown(v, key) and not (v.get(key) or '').strip():
            return 'Wall boiling: {0} is required and has no default in OpenFOAM v13 ({1}).'.format(key, where)
    return saturation_problem(v)


EULER_REQUIRED = {
    'reactionDrivenPhaseChange': ('phases', 'species'),
    'homogeneousCondensation': ('phases', 'specie'),
    'homogeneousLiquidPhaseSeparation': ('phases', 'specie'),
    'KochFriedlanderSintering': ('populationBalance', 'Cs', 'n', 'm', 'Ta'),
    'interfaceTurbulenceDamping': ('phase', 'delta'),
}
EULER_NUMBERS = ('pSatValue', 'A', 'B', 'C', 'solubilityValue', 'Cs', 'n', 'm', 'Ta',
                 'dpMin', 'delta', 'C2', 'betaStar', 'beta')


def euler_shown(v, key) -> bool:
    if key == 'pSatValue':
        return v.get('pSatType') == 'constant'
    if key in ('A', 'B', 'C') and 'pSatType' in v:
        return v.get('pSatType') == 'Antoine'
    if key == 'solubilityValue':
        return v.get('solubilityType') == 'constant'
    if key == 'solubilityValues':
        return v.get('solubilityType') == 'table'
    return True


def euler_problem(model_key, title, v) -> str:
    """'' when an Euler group can be written, else why not."""
    required = list(EULER_REQUIRED.get(model_key, ()))
    required += [k for k in ('pSatValue', 'A', 'B', 'C', 'solubilityValue', 'solubilityValues')
                 if k in v and euler_shown(v, k)]
    for key in required:
        if not (v.get(key) or '').strip():
            return f'{title}: {key} is required (OpenFOAM 13 reads it with lookup).'
    for key in EULER_NUMBERS:
        text = (v.get(key) or '').strip() if key in v else ''
        if text and euler_shown(v, key):
            try:
                float(text)
            except ValueError:
                return f'{title}: {key} must be a number.'
    if 'solubilityValues' in v and euler_shown(v, 'solubilityValues'):
        from foamflow.base.saturation_models import SaturationModelError, function1_temperature_rows
        try:
            function1_temperature_rows(v['solubilityValues'])
        except SaturationModelError as e:
            return f'{title}: {e}'
    return ''


# -- the structured interface composition of massDiffusionLimitedPhaseChange (GAP-V05-25/28)
COMPOSITION_KEYS = ('type', 'species', 'Le', 'pSat', 'pSatValue', 'A', 'B', 'C', 'k')
COMPOSITION_TYPES = ('', 'saturated', 'Henry')


def _is_number(text) -> bool:
    try:
        float(text)
        return True
    except (TypeError, ValueError):
        return False


def phase_names(phases_text) -> list:
    words = (phases_text or '').replace('(', ' ').replace(')', ' ').split()
    return words if len(words) == 2 else []


def composition_problem(names, rows) -> str:
    """'' when the structured interface composition can be written, else why not."""
    for side, row in enumerate(rows):
        model = row.get('type') or ''
        if not model:
            continue
        where = names[side] if names else ('first', 'second')[side] + ' phase'
        species = (row.get('species') or '').split()
        if not species:
            return f'Interface composition in {where}: name the species.'
        if not _is_number(row.get('Le')):
            return f'Interface composition in {where}: Le must be a number.'
        if model == 'saturated':
            if len(species) != 1:
                return (f'Interface composition in {where}: saturated takes exactly one '
                        f'species (OpenFOAM 13 saturated.C:68-75).')
            psat = row.get('pSat')
            keys = ('pSatValue',) if psat == 'constant' else ('A', 'B', 'C') if psat == 'Antoine' else ()
            for key in keys:
                if not _is_number(row.get(key)):
                    return f'Interface composition in {where}: {key} must be a number.'
        else:
            k = (row.get('k') or '').split()
            if len(k) != len(species) or not all(_is_number(x) for x in k):
                return (f'Interface composition in {where}: Henry needs one number k per '
                        f'species (OpenFOAM 13 Henry.C:62-67).')
    return ''


def composition_text(names, rows) -> str:
    """The YAML leaf the structured rows stand for ('' when no side is set)."""
    import yaml
    comps = []
    for side, row in enumerate(rows):
        model = row.get('type') or ''
        if not model or not names:
            continue
        comp = {'frame': names[side], 'type': model,
                'species': (row.get('species') or '').split(),
                'Le': (row.get('Le') or '').strip()}
        if model == 'saturated':
            psat = row.get('pSat')
            if psat == 'constant':
                comp['pSat'] = {'type': 'constant', 'value': (row.get('pSatValue') or '').strip()}
            elif psat == 'Antoine':
                comp['pSat'] = {'type': 'Antoine', **{c: (row.get(c) or '').strip() for c in 'ABC'}}
            else:
                comp['pSat'] = psat
        else:
            comp['k'] = (row.get('k') or '').split()
        comps.append(comp)
    return yaml.safe_dump(comps, default_flow_style=True, sort_keys=False).strip() if comps else ''


def _check_composition(rows):
    if rows is None:
        return
    errors = []
    if not isinstance(rows, list) or len(rows) != 2:
        raise ValidationFailed(errors=[FieldError('composition', 'wrong_type',
                                                  'a list of two objects (first phase, second phase)')])
    for side, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(FieldError(f'composition[{side}]', 'wrong_type', 'an object is expected'))
            continue
        for key, value in row.items():
            if key not in COMPOSITION_KEYS:
                errors.append(FieldError(f'composition[{side}].{key}', 'unknown_field',
                                         f'one of {", ".join(COMPOSITION_KEYS)}'))
            elif value is not None and not isinstance(value, str):
                errors.append(FieldError(f'composition[{side}].{key}', 'wrong_type', 'a text is expected'))
    if errors:
        raise ValidationFailed(errors=errors)


def _phase_change_rules(db, xpath, feature, v, rows):
    """PhaseChangeEditor.save before the group is written, in its order.
    Returns the composed interface composition text (or None)."""
    mechanism = v.get('mechanism')
    if v['enabled'] and mechanism == HTL and _active(db, feature):
        impure = impure_phases(v.get('phases', ''))
        if impure:
            from foamflow.openfoam.constant.phase_properties_euler import heatTransferLimitedPuritySentence
            _refuse(heatTransferLimitedPuritySentence(v.get('phases', ''), impure), xpath + '/mechanism')
        problem = saturation_problem(v)
        if problem:
            _refuse(problem, xpath + '/saturationTemperature')
    if v['enabled'] and mechanism in COEFFICIENT:
        try:  # GAP-V04-4/5: C is required (dimensionedScalar, no default)
            float(v.get('C', ''))
        except ValueError:
            _refuse('Transfer Coefficient C must be a number [kg/m^2/s].', xpath + '/C')
    if rows is None:
        return None
    names = phase_names(v.get('phases', ''))
    if v['enabled'] and mechanism == MDL and _active(db, feature):
        problem = composition_problem(names, rows)
        if problem:
            _refuse(problem, xpath + '/interfaceComposition')
    return composition_text(names, rows)


# ---------------------------------------------------------------------------- groups
def get(model_key: str) -> dict:
    """What the editor of one fvModel group shows when it opens."""
    from ..transaction import require_case
    group, feature, title = _group(model_key)
    db = require_case()
    return {'model_key': model_key, 'group': group, 'feature': feature, 'title': title,
            'state': _state(db, feature).name, 'configured': db.exists(f'{FV_MODELS_XPATH}/{model_key}'),
            'values': shown_values(db, model_key)}


def save(model_key: str, values: dict = None, composition: list = None, title: str = None,
         apply_rules: bool = True) -> dict:
    """FvModelEditor.save (and the adopted editors' saves) on a plain dict;
    a leaf left out keeps the shown value."""
    from foamflow.coredb import coredb
    group, feature, default_title = _group(model_key)
    return save_editor(coredb.CoreDB(), feature, model_key, _specs(model_key), values,
                       title=title or default_title, apply_rules=apply_rules, composition=composition)


def save_editor(db, feature, model_key, field_specs, values=None, *, title='', apply_rules=True,
                composition=None) -> dict:
    """The save of an FvModelEditor of any spec table (inside the caller's
    transaction). ``apply_rules`` False is the plain editor's save: only the
    state gate and the inter-region master rule of FvModelEditor.save apply."""
    _check_values(model_key, values or {}, field_specs)
    _check_composition(composition)
    if composition is not None and model_key != 'phaseChange':
        raise ValidationFailed(errors=[FieldError('composition', 'not_applicable',
                                                  'only the phaseChange group has an interface composition')])
    xpath = f'{FV_MODELS_XPATH}/{model_key}'
    v = shown_values(db, model_key, field_specs)
    v.update(values or {})
    out = {'model_key': model_key, 'written': False, 'interface_composition': None}
    if model_key == 'phaseChange' and apply_rules:
        text = _phase_change_rules(db, xpath, feature, v, composition)
        if text is not None:
            v['interfaceComposition'] = text
            out['interface_composition'] = text
    if not _active(db, feature):
        return out
    if v['enabled'] and apply_rules:
        if model_key == 'wallBoiling':
            problem = wall_boiling_problem(v)
            if problem:
                _refuse(problem, xpath)
        elif model_key in EULER_REQUIRED:
            problem = euler_problem(model_key, title, v)
            if problem:
                _refuse(problem, xpath)
    if model_key == 'interRegionHeatTransfer':
        problem = master_problem(v)
        if problem:
            _refuse(problem, xpath + '/heatTransferCoefficientModel')
    if not db.exists(xpath):
        fvmodels._ensure(db, FV_MODELS_XPATH, model_key)
    fvmodels.write_leaves(db, xpath, field_specs, v)
    out['written'] = True
    return out


# ---------------------------------------------------------------------------- raw leaf
def _raw(leaf):
    if leaf not in RAW_LEAVES:
        raise NotFound(f'no raw fvModels leaf {leaf!r}', field='leaf', choices=sorted(RAW_LEAVES))
    return f'{FV_MODELS_XPATH}/{leaf}', RAW_LEAVES[leaf]


def raw_get(leaf: str) -> dict:
    from ..transaction import require_case
    path, feature = _raw(leaf)
    db = require_case()
    try:
        value = db.getValue(path) or ''
    except Exception:  # noqa: BLE001 - as the editor
        value = ''
    from foamflow.openfoam.feature_availability import FeatureAvailability
    state = FeatureAvailability.from_db(db).state(feature, configured=bool(value.strip()))
    return {'leaf': leaf, 'feature': feature, 'text': value, 'state': state.name}


def raw_save(leaf: str, text: str) -> dict:
    """RawFvModelsEditor.save: the text, when the feature applies."""
    from foamflow.coredb import coredb
    path, feature = _raw(leaf)
    return {'leaf': leaf, 'written': save_raw(coredb.CoreDB(), path, feature, text)}


def save_raw(db, path, feature, text) -> bool:
    """RawFvModelsEditor.save on any raw leaf (inside the caller's transaction)."""
    from foamflow.openfoam.feature_availability import FeatureAvailability
    if not FeatureAvailability.from_db(db).predicate(feature):
        return False
    parent, tag = path.rsplit('/', 1)
    if not db.exists(path):
        fvmodels._ensure(db, parent, tag)
    db.setValue(path, text)
    return True


def raw_deactivate(leaf: str) -> dict:
    """RawFvModelsEditor.deactivate: the leaf has no disabled attribute, so it
    is cleared (an absent leaf stays absent)."""
    from foamflow.coredb import coredb
    path, _feature = _raw(leaf)
    db = coredb.CoreDB()
    present = db.exists(path)
    if present:
        db.setValue(path, '')
    return {'leaf': leaf, 'cleared': present}


# ---------------------------------------------------------------------------- per-phase sources
# FA-RP3-11: optional per-model combustion keys kept by the Phase Combustion JSON
COMBUSTION_KEYS = ('semiImplicit', 'C', 'oxidant', 'version', 'C1', 'C2', 'Cgamma', 'Ctau', 'exp1', 'exp2',
                   'zones', 'childModel')
NS = '{https://foamflow.org}'


def _key_text(value):
    """RV-MESH-2: a JSON list (zoneCombustion zones) is stored space-separated."""
    return ' '.join(str(v) for v in value) if isinstance(value, (list, tuple)) else str(value)


def per_phase_base(db) -> str:
    from foamflow.coredb.region_db import RegionDB
    regions = db.getRegions()
    return (RegionDB.getXPath(regions[0]) + '/phaseInteractions/interactionModels/eulerEuler') if regions else ''


def parse_specs(text) -> list:
    """The objects of a JSON text (an object or a list); [] when it does not parse."""
    try:
        data = json.loads((text or '').strip() or '[]')
        data = data if isinstance(data, list) else [data]
        return [d for d in data if isinstance(d, dict)]   # FA-A02-7: only objects are specs
    except Exception:  # noqa: BLE001 - as the editor
        return []


def per_phase_problems(phase_combustion='', phase_chemistry='', field_sources='') -> list:
    """FA-A02-7: one message per JSON text that is not an object or a list of objects."""
    out = []
    for label, text in (('Phase Combustion', phase_combustion), ('Phase Chemistry', phase_chemistry),
                        ('PBE Field Sources', field_sources)):
        text = (text or '').strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except ValueError as exc:
            out.append(f'{label}: not valid JSON ({exc})')
            continue
        items = data if isinstance(data, list) else [data]
        if not all(isinstance(d, dict) for d in items):
            out.append(f'{label}: must be a JSON object or a list of objects')
    return out


def per_phase_get() -> dict:
    """PerPhaseSourcesEditor.load without widgets: the three JSON texts."""
    from ..transaction import require_case
    from foamflow.openfoam.feature_availability import FeatureAvailability
    db = require_case()
    base = per_phase_base(db)
    combustion, chemistry, sources = [], [], []
    if base and db.exists(base):
        try:
            for element in db.getElements(base + '/phaseCombustion'):
                combustion.append({
                    'phase': element.get('phase', ''),
                    'model': element.findtext(NS + 'model') or 'PaSR',
                    'Cmix': element.findtext(NS + 'Cmix') or '',  # DF-05: no invented 1.0
                    **{k: element.findtext(NS + k) for k in COMBUSTION_KEYS if element.findtext(NS + k)},
                })
        except Exception:  # noqa: BLE001
            log.debug('could not load phaseCombustion entries', exc_info=True)
        try:
            for element in db.getElements(base + '/phaseChemistry'):
                item = {'phase': element.get('phase', '')}
                for child in element:
                    item[child.tag.split('}', 1)[-1]] = child.text or ''
                chemistry.append(item)
        except Exception:  # noqa: BLE001
            log.debug('could not load phaseChemistry entries', exc_info=True)
        try:
            for element in db.getElements(base + '/rawFieldSources'):
                sources.append({'field': element.get('field', ''), 'body': element.text or ''})
        except Exception:  # noqa: BLE001
            log.debug('could not load rawFieldSources entries', exc_info=True)
    texts = {'phase_combustion': json.dumps(combustion) if combustion else '',
             'phase_chemistry': json.dumps(chemistry) if chemistry else '',
             'field_sources': json.dumps(sources) if sources else ''}
    configured = any(t.strip() for t in texts.values())
    state = FeatureAvailability.from_db(db).state('per_phase_sources', configured=configured)
    return {**texts, 'state': state.name}


def _prune(db, base, tag, key, text):
    try:
        data = json.loads((text or '').strip() or '[]')
    except Exception:  # noqa: BLE001 - text that does not parse removes nothing
        return
    data = data if isinstance(data, list) else [data]
    kept = {str(sp.get(key, '')) for sp in data if isinstance(sp, dict)}
    if not db.exists(base + '/' + tag):
        return
    for el in list(db.getElements(base + '/' + tag)):
        value = el.get(key, '')
        if value not in kept:
            path = base + f'/{tag}[@{key}="{value}"]'
            while db.exists(path):
                db.removeElement(path)


def ensure_euler_container(db, region_xpath, base) -> None:
    """interactionModels is xs:any/processContents=skip, so the container can
    be created on a non-Euler case where it is not pre-built. A failure is
    raised (FA-A56-13: the host's transaction rolls back and shows it)."""
    root = region_xpath + '/phaseInteractions'
    try:
        if not db.exists(root + '/interactionModels'):
            db.addElementFromString(root, '<interactionModels xmlns="https://foamflow.org"/>')
        if not db.exists(base):
            db.addElementFromString(root + '/interactionModels', '<eulerEuler xmlns="https://foamflow.org"/>')
    except Exception:
        log.debug('could not create the eulerEuler container', exc_info=True)
        raise


def save_per_phase(db, phase_combustion='', phase_chemistry='', field_sources='', table_edited=False) -> bool:
    """PerPhaseSourcesEditor.save on the three JSON texts (inside the caller's
    transaction). Field sources are written for any solver family; the
    phase combustion / chemistry entries only where the Euler predicate holds."""
    from foamflow.openfoam.feature_availability import FeatureAvailability
    euler = FeatureAvailability.from_db(db).supports_per_phase_sources()
    base = per_phase_base(db); _refuse_blank_pasr_cmix(phase_combustion if euler else '')  # DF-05
    if not base:
        return False
    if not db.exists(base):
        from foamflow.coredb.region_db import RegionDB
        ensure_euler_container(db, RegionDB.getXPath(db.getRegions()[0]), base)
    # FA-A42-3: the JSON text is the whole stored set
    if euler:
        _prune(db, base, 'phaseCombustion', 'phase', phase_combustion)
        _prune(db, base, 'phaseChemistry', 'phase', phase_chemistry)
    _prune(db, base, 'rawFieldSources', 'field', field_sources)
    for spec in (parse_specs(phase_combustion) if euler else []):
        phase = spec.get('phase')
        if not phase:
            continue
        path = base + f'/phaseCombustion[@phase="{phase}"]'
        while db.exists(path):
            db.removeElement(path)
        db.addElementFromString(
            base, '<phaseCombustion xmlns="https://foamflow.org" '
            f'phase="{escape(phase)}"><model>{escape(str(spec.get("model", "PaSR")))}</model>'
            + (f'<Cmix>{escape(str(spec["Cmix"]).strip())}</Cmix>' if str(spec.get('Cmix', '')).strip() else '') + ''.join(
                f'<{k}>{escape(_key_text(spec[k]))}</{k}>' for k in COMBUSTION_KEYS if k in spec)
            + '</phaseCombustion>')
    for spec in (parse_specs(phase_chemistry) if euler else []):
        phase = spec.get('phase')
        if not phase:
            continue
        path = base + f'/phaseChemistry[@phase="{phase}"]'
        while db.exists(path):
            db.removeElement(path)
        body = ''.join(f'<{key}>{escape(str(value))}</{key}>' for key, value in spec.items() if key != 'phase')
        db.addElementFromString(
            base, f'<phaseChemistry xmlns="https://foamflow.org" phase="{escape(phase)}">{body}</phaseChemistry>')
    if table_edited:
        # A row removed in the table is removed from the case too.
        kept = {sp.get('field') for sp in parse_specs(field_sources)}
        for el in list(db.getElements(base + '/rawFieldSources') if db.exists(base + '/rawFieldSources') else []):
            f = el.get('field', '')
            if f not in kept:
                db.removeElement(base + f'/rawFieldSources[@field="{f}"]')
    for spec in parse_specs(field_sources):
        field = spec.get('field')
        if not field:
            continue
        path = base + f'/rawFieldSources[@field="{field}"]'
        if db.exists(path):
            db.removeElement(path)
        db.addElementFromString(
            base, '<rawFieldSources xmlns="https://foamflow.org" '
            f'field="{escape(field)}">{escape(str(spec.get("body", "")))}</rawFieldSources>')
    return True


def per_phase_save(phase_combustion: str = '', phase_chemistry: str = '', field_sources: str = '',
                   table_edited: bool = False) -> dict:
    from foamflow.coredb import coredb
    written = save_per_phase(coredb.CoreDB(), phase_combustion or '', phase_chemistry or '',
                             field_sources or '', bool(table_edited))
    return {'written': written}


# ---------------------------------------------------------------------------- field sources table
def save_field_sources(db, region, sources) -> None:
    """FieldSourcesWidget.save: the table rows ([{field, source: {kind: {...}}}])
    replace every rawFieldSources element of the region, one element per field."""
    import yaml
    from foamflow.coredb.region_db import RegionDB
    region_xpath = RegionDB.getXPath(region)
    base = region_xpath + '/phaseInteractions/interactionModels/eulerEuler'
    if not db.exists(base):
        ensure_euler_container(db, region_xpath, base)
    if not db.exists(base):
        raise LookupError(f'field sources: {base} could not be created')  # FA-A56-13
    while db.exists(base + '/rawFieldSources'):
        db.removeElement(base + '/rawFieldSources')
    merged = {}
    for e in sources:
        merged.setdefault(e['field'], {}).update(e['source'])
    for field, source in merged.items():
        body = yaml.safe_dump(source, sort_keys=False)
        db.addElementFromString(
            base, f'<rawFieldSources xmlns="https://foamflow.org" '
                  f'field="{escape(str(field))}">{escape(body)}</rawFieldSources>')


def field_sources_save(region: str = '', sources: list = None) -> dict:
    from foamflow.coredb import coredb
    rows = sources or []
    errors = []
    for i, e in enumerate(rows):
        if not (isinstance(e, dict) and isinstance(e.get('field'), str) and isinstance(e.get('source'), dict)):
            errors.append(FieldError(f'sources[{i}]', 'wrong_type', 'an object {field: text, source: object}'))
    if errors:
        raise ValidationFailed(errors=errors)
    save_field_sources(coredb.CoreDB(), region, rows)
    return {'region': region, 'fields': len({e['field'] for e in rows})}


# ---------------------------------------------------------------------------- additional fvModels
def case_modules():
    """FA-A28-6: the case's solver modules (None = unknown, no filter)."""
    try:
        from foamflow.openfoam.constant.fv_models_constant import case_solver_modules
        return case_solver_modules()
    except Exception:  # noqa: BLE001
        return None


def validation_messages(text: str, modules=None) -> list:
    """Problems with a YAML additionalModels text ([] when it is fine)."""
    import yaml
    from foamflow.base.fv_models import v13_registry
    if not (text or '').strip():
        return []
    try:
        items = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [f'YAML error: {exc}']
    if not isinstance(items, list):
        return ['The text must be a YAML list of models, each with a "kind".']
    try:
        return [f'entry {i + 1}: {msg}' if isinstance(i, int) else str(i)
                for i, msg in v13_registry.validate_models(items, modules)]
    except Exception as exc:  # advisory only
        return [str(exc)]


def template_for(kind: str) -> str:
    from foamflow.base.fv_models import v13_registry
    spec = v13_registry.SPECS.get(kind)
    if spec is None:
        return ''
    lines = [f'- kind: {kind}', f'  name: {kind}1']
    for key in spec.get('required', ()):
        lines.append(f'  {key}: ')
    return '\n'.join(lines) + '\n'


def offered_kinds(modules) -> list:
    from foamflow.base.fv_models import v13_registry
    return sorted(v13_registry.SPECS) if modules is None else sorted(v13_registry.kinds_for_modules(modules))


def additional_get() -> dict:
    from ..transaction import require_case
    db = require_case()
    try:
        value = db.getValue(f'{FV_MODELS_XPATH}/{ADDITIONAL_LEAF}') or ''
    except Exception:  # noqa: BLE001 - as the editor
        value = ''
    modules = case_modules()
    return {'text': value, 'kinds': offered_kinds(modules), 'problems': validation_messages(value, modules)}


def additional_template(kind: str, text: str = '') -> dict:
    """The Insert template button: ``text`` with the template of ``kind`` appended."""
    from foamflow.base.fv_models import v13_registry
    if kind not in v13_registry.SPECS:
        raise ValidationFailed(errors=[FieldError('kind', 'not_a_choice', f'unknown fvModel kind {kind!r}')])
    text = _block_style_list(text)  # FF-0778: '[]' / blank -> '', a flow-style list -> block style
    if text and not text.endswith('\n'):
        text += '\n'
    return {'kind': kind, 'text': text + template_for(kind)}


def save_additional(db, text) -> bool:
    path = f'{FV_MODELS_XPATH}/{ADDITIONAL_LEAF}'
    if not db.exists(path):
        if not text.strip():
            return False
        parent, tag = path.rsplit('/', 1)
        fvmodels._ensure(db, parent, tag)
    db.setValue(path, text)
    return True


def additional_save(text: str) -> dict:
    """AdditionalFvModelsEditor.save: the YAML text (validation is advisory);
    an empty text on an absent leaf writes nothing."""
    from foamflow.coredb import coredb
    return {'written': save_additional(coredb.CoreDB(), text or ''), 'problems': validation_messages(
        text or '', case_modules())}


# ---------------------------------------------------------------------------- the catalogue
def operations() -> list:
    from ..operations import Operation, Param
    keys = sorted(GROUPS)
    w = dict(writes=True, transaction='command')
    src = 'foamflow/view/setup/models/fvmodel_editor.py '
    text_map = {'type': 'object', 'additionalProperties': {'type': ['string', 'boolean', 'array', 'null']}}
    row_schema = {'type': 'object', 'properties': {k: {'type': 'string'} for k in COMPOSITION_KEYS},
                  'additionalProperties': False}
    return [
        Operation('models.fvmodels.get', 'models', get,
                  (Param('model_key', 'string', choices=tuple(keys),
                         description='the fvModel element under /models/fvModels'),),
                  result='object', errors=('not_found', 'no_case'),
                  description='{model_key, group, feature, title, state, configured, values}: what the '
                              "group's editor shows (values: enabled and one entry per leaf)",
                  source=src + 'FvModelEditor.load'),
        Operation('models.fvmodels.save', 'models', save,
                  (Param('model_key', 'string', choices=tuple(keys),
                         description='the fvModel element under /models/fvModels'),
                   Param('values', 'object', required=False, nullable=True, schema=text_map,
                         description='{enabled: bool, <leaf>: text | bool | [x, y, z]}; a leaf left out '
                                     "keeps the shown value (get's values)"),
                   Param('composition', 'array', required=False, nullable=True,
                         schema={'type': 'array', 'items': row_schema, 'minItems': 2, 'maxItems': 2},
                         description='phaseChange only: the structured interface composition, one row per '
                                     'phase of the pair {type: ""|saturated|Henry, species, Le, pSat, pSatValue, '
                                     'A, B, C, k}; it replaces interfaceComposition'),
                   Param('title', 'string', required=False, nullable=True,
                         description="the group's title in the refusal sentences (default: the window's title)"),
                   Param('apply_rules', 'boolean', required=False, default=True,
                         description="the group's rules (phase change, wall boiling, Euler keywords); False is "
                                     "the plain editor's save, as for a group the window shows without them")),
                  result='object',
                  errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed'),
                  description="{model_key, written, interface_composition}: the group's save (written only "
                              'when the feature applies to the case); the phase change, wall boiling, Euler '
                              'and inter-region master rules refuse with the editor\'s sentence', **w,
                  source=src + 'FvModelEditor.save, PhaseChangeEditor.save, WallBoilingEditor.save, '
                               'EulerFvModelEditor.save'),
        Operation('models.fvmodels.raw.get', 'models', raw_get,
                  (Param('leaf', 'string', choices=tuple(sorted(RAW_LEAVES))),), result='object',
                  errors=('not_found', 'no_case'), description='{leaf, feature, text, state}',
                  source=src + 'RawFvModelsEditor.load'),
        Operation('models.fvmodels.raw.save', 'models', raw_save,
                  (Param('leaf', 'string', choices=tuple(sorted(RAW_LEAVES))),
                   Param('text', 'string', description='the raw YAML text')),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed'),
                  description='{leaf, written}: the raw leaf, written when the feature applies', **w,
                  source=src + 'RawFvModelsEditor.save'),
        Operation('models.fvmodels.raw.deactivate', 'models', raw_deactivate,
                  (Param('leaf', 'string', choices=tuple(sorted(RAW_LEAVES))),),
                  result='object', errors=('not_found', 'no_case', 'persistence_failed'),
                  description='{leaf, cleared}: the Deactivate button of the raw group (clears the text)', **w,
                  source=src + 'RawFvModelsEditor.deactivate'),
        Operation('models.fvmodels.per_phase_sources.get', 'models', per_phase_get, (), result='object',
                  errors=('no_case',),
                  description='{phase_combustion, phase_chemistry, field_sources, state}: the three JSON texts',
                  source=src + 'PerPhaseSourcesEditor.load'),
        Operation('models.fvmodels.per_phase_sources.save', 'models', per_phase_save,
                  (Param('phase_combustion', 'string', required=False,
                         description='JSON object or list: {phase, model, Cmix, ...}; left out keeps it'),
                   Param('phase_chemistry', 'string', required=False,
                         description='JSON object or list: {phase, <key>: value}; left out keeps it'),
                   Param('field_sources', 'string', required=False,
                         description='JSON object or list: {field, body (YAML sources dict)}; left out keeps it'),
                   Param('table_edited', 'boolean', required=False, default=False,
                         description='the structured table was edited: a field it no longer lists is removed')),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{written}: each JSON text given is the whole stored set of its kind (a text '
                              'that is not a JSON object or list of objects is refused)', **w,
                  source=src + 'PerPhaseSourcesEditor.save'),
        Operation('models.fvmodels.field_sources.save', 'models', field_sources_save,
                  (Param('region', 'string', required=False, default='', description="region name ('' = single)"),
                   Param('sources', 'array', required=False, nullable=True,
                         schema={'type': 'array', 'items': {
                             'type': 'object', 'required': ['field', 'source'],
                             'properties': {'field': {'type': 'string'}, 'source': {'type': 'object'}}}},
                         description='[{field, source: {kind: {type, ...}}}]; rows of one field are merged; '
                                     'left out keeps the stored rows')),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{region, fields}: replaces every rawFieldSources element of the region', **w,
                  source='foamflow/view/setup/models/field_sources_widget.py FieldSourcesWidget.save'),
        Operation('models.fvmodels.additional.get', 'models', additional_get, (), result='object',
                  errors=('no_case',), description='{text, kinds, problems}',
                  source='foamflow/view/setup/models/additional_fvmodels_editor.py AdditionalFvModelsEditor.load'),
        Operation('models.fvmodels.additional.template', 'models', additional_template,
                  (Param('kind', 'string', description="a v13 fvModel type of get's kinds"),
                   Param('text', 'string', required=False, default='', description='the text to append to')),
                  result='object', errors=('validation_failed',), needs_case=False, reads=False,
                  description='{kind, text}: the Insert template button',
                  source='foamflow/view/setup/models/additional_fvmodels_editor.py '
                         'AdditionalFvModelsEditor.insert_template'),
        Operation('models.fvmodels.additional.save', 'models', additional_save,
                  (Param('text', 'string', description='YAML list of {kind, name, ...}'),),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{written, problems}: the Additional v13 fvModels text (problems are advisory)', **w,
                  source='foamflow/view/setup/models/additional_fvmodels_editor.py AdditionalFvModelsEditor.save'),
    ]


# ---------------------------------------------------------------------------- FF-0412 / FF-0315 / FF-0383
# Appended at the module tail: lines above are register-cited (FF-H712); the former functions are
# reachable through __wrapped__.
def _save_editor_changed_only(db, feature, model_key, field_specs, values=None, *, title='', apply_rules=True,
                              composition=None) -> dict:
    """FF-0412: an untouched save writes nothing -- the values equal what the editor shows, so
    no group is created and no leaf is rewritten (the Multi-Region Coupling page's Save called
    this for both inter-region groups on every press).  FF-0315: the heatTransfer group's
    numeric leaves are checked as models.energy.save checks them (fvmodels.check_numbers)."""
    _check_values(model_key, values or {}, field_specs)
    shown = shown_values(db, model_key, field_specs)
    v = dict(shown)
    v.update(values or {})
    if composition is None and model_key != 'phaseChange' and v == shown:
        return {'model_key': model_key, 'written': False, 'interface_composition': None}
    group = GROUPS.get(model_key, (None,))[0]
    if group in fvmodels.MODEL_KEYS and _active(db, feature):
        fvmodels.check_numbers(group, v, shown, 'values')
    return _save_editor_changed_only.__wrapped__(db, feature, model_key, field_specs, values, title=title,
                                                 apply_rules=apply_rules, composition=composition)


_save_editor_changed_only.__wrapped__ = save_editor
save_editor = _save_editor_changed_only


def parse_problem(text: str) -> str:
    """FF-0383: '' when the Additional fvModels text parses as the YAML list the case writer
    reads, else the reason (the status line's first message).  The registry's other messages
    stay advisory."""
    import yaml
    if not (text or '').strip():
        return ''
    try:
        items = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return f'YAML error: {exc}'
    if not isinstance(items, list):
        return 'The text must be a YAML list of models, each with a "kind".'
    return ''


def _save_additional_parsed(db, text) -> bool:
    """FF-0383: a text that does not parse is refused (it was saved although the page's own
    status line flagged it); FF-0412: the stored text unchanged writes nothing."""
    problem = parse_problem(text)
    if problem:
        raise ValidationFailed(errors=[FieldError('additional', 'schema_refused',
                                                  f'Additional fvModels: {problem}. Correct the text or clear it', reason='not_parsed')])
    path = f'{FV_MODELS_XPATH}/{ADDITIONAL_LEAF}'
    if db.exists(path) and (db.getValue(path) or '') == text:
        return False
    return _save_additional_parsed.__wrapped__(db, text)


_save_additional_parsed.__wrapped__ = save_additional
save_additional = _save_additional_parsed


# ---------------------------------------------------------------------------- local API review G-S1: per-phase sources
# models.fvmodels.per_phase_sources.save: a text the caller leaves out keeps the
# stored set of its kind (it used to read as '' and removed every stored entry of
# that kind), and a given text that is not a JSON object or list of objects is
# refused with its field (per_phase_problems had no caller; such a text was saved
# as "removes nothing").
_KEEP_STORED = '\x00keep stored'      # not JSON: _prune removes nothing, parse_specs gives []
_PER_PHASE_FIELDS = (('phase_combustion', 'Phase Combustion'), ('phase_chemistry', 'Phase Chemistry'),
                     ('field_sources', 'PBE Field Sources'))
_per_phase_save_omitted_is_empty = per_phase_save


def per_phase_save(phase_combustion: str = None, phase_chemistry: str = None, field_sources: str = None,  # noqa: F811
                   table_edited: bool = False) -> dict:
    given = {'phase_combustion': phase_combustion, 'phase_chemistry': phase_chemistry,
             'field_sources': field_sources}
    errors = []
    for name, _label in _PER_PHASE_FIELDS:
        text = given[name]
        if text is not None and not isinstance(text, str):
            errors.append(FieldError(name, 'wrong_type', f'{name}: a JSON text is expected'))
            continue
        for message in per_phase_problems(**{name: text or ''}):
            errors.append(FieldError(name, 'schema_refused', message))
    if errors:
        raise ValidationFailed(errors=errors)
    texts = {n: (_KEEP_STORED if t is None else t) for n, t in given.items()}
    return _per_phase_save_omitted_is_empty(**texts, table_edited=bool(table_edited) and field_sources is not None)


per_phase_save.__wrapped__ = _per_phase_save_omitted_is_empty


# models.fvmodels.field_sources.save: the region is one of the case's regions, and
# `sources` left out keeps the stored field sources (it read as [] and removed
# every rawFieldSources element of the region).
_field_sources_save_omitted_is_empty = field_sources_save


def field_sources_save(region: str = '', sources: list = None) -> dict:  # noqa: F811
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    regions = [str(r or '') for r in db.getRegions()]
    if not isinstance(region, str) or region not in regions:
        raise ValidationFailed(errors=[FieldError('region', 'not_a_choice',
                                                  f'{region!r} is not a region of the case: '
                                                  + ', '.join(repr(r) for r in regions))])
    if sources is None:
        from foamflow.coredb.region_db import RegionDB
        xpath = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler/rawFieldSources'
        stored = db.getElements(xpath) if db.exists(xpath) else []
        return {'region': region, 'fields': len({el.get('field', '') for el in stored})}
    return _field_sources_save_omitted_is_empty(region, sources)


field_sources_save.__wrapped__ = _field_sources_save_omitted_is_empty


# FF-0790 (appended so no cited line moves, FF-H712): the Phase Change editor's save asks the
# coefficientPhaseChange species rule (v13 phaseChange::setSpecies, phaseChange.C:179-217) as
# heatTransferLimited asks the purity rule; coefficientMassTransfer has no species rule.
_phase_change_rules_before_ff0790 = _phase_change_rules


def _phase_change_rules(db, xpath, feature, v, rows):  # noqa: F811
    if v.get('enabled') and v.get('mechanism') == 'coefficientPhaseChange' and _active(db, feature):
        from foamflow.openfoam.constant.phase_properties_euler import (
            coefficientPhaseChangeSpeciesProblem, coefficientSpecies)
        phases = v.get('phases', '')
        problem = coefficientPhaseChangeSpeciesProblem(phases, coefficientSpecies(v.get('species', '')),
                                                       impure_phases(phases))
        if problem:
            _refuse(problem, xpath + '/species')
    return _phase_change_rules_before_ff0790(db, xpath, feature, v, rows)


def _block_style_list(text) -> str:
    """FF-0778: the stored Additional fvModels text as block YAML that a block ``- kind:`` item
    can follow. An empty list (``[]``) or blank text is '' (the template is the whole text); a
    non-empty flow-style list is re-dumped block-style; any other text is kept as typed (a text
    that does not parse keeps its own YAML error on the page)."""
    import yaml
    text = text or ''
    if not text.strip():
        return ''
    try:
        items = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    if items == []:
        return ''
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]
    if isinstance(items, list) and lines and lines[0].startswith('['):
        return yaml.safe_dump(items, default_flow_style=False, sort_keys=False)
    return text


# DF-05 (GW.6, owner yes 2026-12-07): PaSR reads Cmix with no default (v13
# src/combustionModels/PaSR/PaSR.C:52, lookup<scalar>("Cmix")); a per-phase PaSR entry with a
# blank Cmix is refused, never filled with an invented 1.0 (the v13 PaSR tutorials use 1.0).
def _refuse_blank_pasr_cmix(phase_combustion) -> None:
    errors = []
    for spec in parse_specs(phase_combustion):
        if str(spec.get('model', 'PaSR')) == 'PaSR' and not str(spec.get('Cmix', '')).strip():
            errors.append(FieldError('phase_combustion', 'empty',
                                     f"Phase {spec.get('phase') or '?'}: Cmix is required by PaSR (PaSR.C:52); "
                                     'enter a mixing constant, e.g. 1.0 (PaSR tutorials)'))
    if errors:
        raise ValidationFailed(errors=errors)


# ---------------------------------------------------------------------------- DF-05 for a phase zoneCombustion child (fx8)
# A phase's zoneCombustion builds its submodel from zoneCombustionProperties.<phase> (zoneCombustion.C:130-137;
# combustionModelNew.C:42 thermo.phasePropertyName) and a PaSR submodel reads Cmix from its PaSRCoeffs with no default
# (PaSR.C:52). The phase writer takes the submodel's Cmix from the same entry (phase_combustion_properties.py
# _combustionDict, childModel defaults to PaSR there), so the save refuses a blank one for that entry too.
_refuse_blank_pasr_cmix_before_zone_child = _refuse_blank_pasr_cmix


def _refuse_blank_pasr_cmix(phase_combustion) -> None:  # noqa: F811 -- fx8 end-of-file override
    _refuse_blank_pasr_cmix_before_zone_child(phase_combustion)
    errors = []
    for spec in parse_specs(phase_combustion):
        if str(spec.get('model', 'PaSR')) == 'zoneCombustion' and str(spec.get('childModel') or 'PaSR') == 'PaSR' \
                and not str(spec.get('Cmix', '')).strip():
            errors.append(FieldError('phase_combustion', 'empty',
                                     f"Phase {spec.get('phase') or '?'}: Cmix is required by PaSR, the zoneCombustion "
                                     'child model (read from PaSRCoeffs in zoneCombustionProperties.<phase> with no '
                                     'default, PaSR.C:52); enter a mixing constant in "Cmix", e.g. 1.0 (PaSR '
                                     'tutorials), or choose another "childModel"'))
    if errors:
        raise ValidationFailed(errors=errors)


_refuse_blank_pasr_cmix.__wrapped__ = _refuse_blank_pasr_cmix_before_zone_child
