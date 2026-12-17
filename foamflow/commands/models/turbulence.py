# -*- coding: utf-8 -*-
"""Turbulence model (work package S1-4, part C): the Turbulence dialog
(foamflow/view/setup/models/turbulence_dialog.py, with its switch in
turbulence_switch.py) as commands.

``models.turbulence.get``  -- what the dialog shows: the models its selector
    offers (in the selector's order, with ``enabled`` false for an LES/DES
    model on a steady case), the selection, the constants of the selected
    model, the length-scale (delta) model, the ``turbulence on|off`` switch,
    the expert overrides, the optional leaves, Prt, Sct and the ouForce
    group. ``model`` asks what the dialog shows once that model is picked.
``models.turbulence.save`` -- the dialog's OK in one transaction, writing in
    the dialog's order (printCoeffs, the switch, the overrides, the optional
    leaves, the model, delta, Sct, the constants, Prt, ouForce). A key left
    out keeps the value the dialog shows.

OpenFOAM 13 is the only backend. The dialog's legacy taxonomy (the eight
family radios and their k-epsilon / k-omega / DES / LES panels and
constants) is hidden there and never saved, so it has no parameter.
"""
from __future__ import annotations

from ..errors import FieldError, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import fvmodels

XPATH = '/models/turbulenceModels'
# The selector's family groups, in the dialog's order
# (TurbulenceModelDialog._V13_FAMILY_ORDER; the proof test keeps them equal).
FAMILY_ORDER = ('spalart-allmaras', 'k-epsilon', 'multiphase-rans', 'k-omega', 'transition',
                'reynolds-stress', 'v2f', 'subgrid-scale', 'DES')
# v13 LESdelta type names the Length-Scale Model combo offers (lesDelta).
DELTA_CHOICES = ('cubeRootVol', 'vanDriest', 'smooth', 'maxDeltaxyz', 'IDDESDelta', 'Prandtl')
DELTA_FAMILIES = ('subgrid-scale', 'DES')
OPTIONAL = ('kMin', 'yPlusCutOff', 'minWallFaceFraction')
LES_FILTERS = ('simple', 'laplace', 'anisotropic')  # v13 LES/LESfilters
PRT_LABEL = 'Energy Prandtl Number'
WALL_PRT_LABEL = 'Wall Prandtl Number'
SCT_LABEL = 'Turbulent Schmidt Number'


# ---------------------------------------------------------------------------- rules
def les_filter_problem(values: dict) -> str:
    """FA-RL9-5: the LES filter is one v13 builds, and laplace / anisotropic
    get the widthCoeff they look up (laplaceFilter.C:67, anisotropicFilter.C:122)."""
    name = (values.get('filter') or '').strip()
    if name not in LES_FILTERS:
        return f"filter must be one of {', '.join(LES_FILTERS)}, not '{name}'."
    if name != 'simple':
        width = (values.get('widthCoeff') or '').strip()
        try:
            float(width)
        except ValueError:
            return f'The {name} filter needs a numeric widthCoeff.'
    return ''


def same_coeff(text, default) -> bool:
    """True when the text equals the registry default (numerically when both parse)."""
    text = (text or '').strip()
    try:
        return float(text) == float(default)
    except (TypeError, ValueError):
        return text == str(default)


def case_builds_model(key) -> bool:
    """FA-RL1-13: buoyantKEpsilon looks up g (buoyantKEpsilon.C:89-91), which
    the case builds only for the buoyant p_rgh formulation (or a VoF module)."""
    if key != 'buoyantKEpsilon':
        return True
    try:
        from foamflow.openfoam import solver
        return bool(solver.usePrgh())
    except Exception:  # noqa: BLE001 - no case state: keep the registry offer
        return True


def solver_family() -> str:
    """The registry family of the active solver module (the dialog's caption)."""
    from foamflow.openfoam.feature_availability import FeatureAvailability
    # LWB-048 / FA-RG-1 module tables (the dialog re-exports the same rule)
    from .turbulence_family import moduleSolverFamily
    return moduleSolverFamily(FeatureAvailability.from_db().solver_family())


def _registry():
    from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
    return TurbulenceRegistry.instance()


def registry_key(model: str) -> str:
    """The registry key of a selection ('inviscid' is laminar)."""
    return 'laminar' if model == 'inviscid' else model


def offered_models() -> list:
    """[{key, label, family, enabled}]: the selector's radios, in its order."""
    from foamflow.coredb.general_db import GeneralDB
    registry = _registry()
    family = solver_family()
    transient = GeneralDB.isTimeTransient()
    out = [{'key': 'inviscid', 'label': 'Inviscid', 'family': 'basic', 'enabled': True},
           {'key': 'laminar', 'label': 'Laminar', 'family': 'basic', 'enabled': True}]
    from foamflow.openfoam import v13_support  # T9-V: hide what v13 has no table entry for
    module = v13_support.active_module()
    for fam in FAMILY_ORDER:
        for m in registry.get_models(solver_family=family):
            if (m.family == fam and m.gui_status == 'implemented' and m.key != 'laminar'
                    and case_builds_model(m.key)
                    and v13_support.is_supported('model', module, 'turbulence:' + m.key)):
                out.append({'key': m.key, 'label': m.label, 'family': fam,
                            'enabled': not (m.simulation_type == 'LES' and not transient)})
    return out


def stored_model(db, offered_keys) -> str:
    """The selection the dialog opens with: inviscid, else the stored model key;
    laminar when the selector does not offer it (FF-0023 substitution)."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    target = ('inviscid' if db.getValue(XPATH + '/model') == 'inviscid'
              else TurbulenceModelsDB.getModelKey(db))
    return target if target in offered_keys else 'laminar'


def shown_delta(db) -> str:
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    value = TurbulenceModelsDB.getDeltaModel(db)
    return value if value in DELTA_CHOICES else DELTA_CHOICES[0]


def registry_coefficients(key: str) -> dict:
    """{name: registry info} of a selection's constants, in the registry's order."""
    entry = _registry().get_model(registry_key(key))
    return dict((entry.coefficients or {}) if entry else {})


def _choices(info) -> list:
    return [str(c) for c in info.get('choices') or ()]


def coefficient_info(key: str) -> dict:
    """{name: {default, optional, choices, type}} as plain JSON."""
    return {name: {'default': str(info.get('default', '')), 'optional': bool(info.get('optional')),
                   'choices': _choices(info), 'type': str(info.get('type', 'float'))}
            for name, info in registry_coefficients(key).items()}


def shown_coefficients(db, key: str) -> dict:
    """The constants the dialog shows for a model: the stored value, else the
    registry default; a choice list shows its first item for a value it lacks."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    rkey = registry_key(key)
    out = {}
    for name, info in registry_coefficients(key).items():
        value = TurbulenceModelsDB.getCoeffValue(rkey, name, db)
        value = str(info.get('default', '')) if value is None else str(value)
        choices = _choices(info)
        if choices and value not in choices:
            value = choices[0]
        out[name] = value
    return out


def _eget(db, xpath, default=''):
    try:
        return db.getValue(xpath) or default
    except LookupError:
        return default


def _eset(db, xpath, value):
    try:
        db.setValue(xpath, str(value))
    except LookupError:
        pass


def shown(db) -> dict:
    """Every value the dialog opens with (the keys of ``save``)."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    offered = [m['key'] for m in offered_models()]
    model = stored_model(db, offered)
    return {
        'model': model,
        'delta': shown_delta(db),
        'coefficients': shown_coefficients(db, model),
        'turbulence': _eget(db, XPATH + '/turbulence', 'true').lower() != 'false',
        'raw_momentum_transport': _eget(db, XPATH + '/expert/rawMomentumTransport'),
        'raw_model_coeffs': _eget(db, XPATH + '/expert/rawModelCoeffs'),
        'optional': {n: TurbulenceModelsDB.getOptionalSetting(n, db) or '' for n in OPTIONAL},
        'energy_prandtl_number': TurbulenceModelsDB.getEnergyPrandtlNumber(db),
        'wall_prandtl_number': TurbulenceModelsDB.getWallPrandtlNumber(db),
        'delta_coefficients': _delta_db().get(db),
        'turbulent_schmidt_number': (TurbulenceModelsDB.getTurbulentSchmidtNumber(db)
                                     if ModelsDB.isSpeciesModelOn() else ''),
        'ou_force': fvmodels.group_values(db, 'ou_force'),
    }


# ---------------------------------------------------------------------------- checks
def _refuse(field, code, message):
    raise ValidationFailed(errors=[FieldError(field, code, message)])


def _check_text_map(field, values, names):
    if values is None:
        return
    if not isinstance(values, dict):
        _refuse(field, 'wrong_type', 'an object is expected')
    errors = []
    for name, value in values.items():
        if name not in names:
            errors.append(FieldError(f'{field}.{name}', 'unknown_field', f'no {field} entry {name!r}'))
        elif not isinstance(value, str):
            errors.append(FieldError(f'{field}.{name}', 'wrong_type', 'a text is expected'))
    if errors:
        raise ValidationFailed(errors=errors)


def _delta_db():
    from foamflow.coredb import turbulence_delta_db
    return turbulence_delta_db


def _check_delta_coefficients(values):
    """FF-0443: {delta: {name: text}} of the LES delta sub-dictionaries."""
    if values is None:
        return
    if not isinstance(values, dict):
        _refuse('delta_coefficients', 'wrong_type', 'an object is expected')
    specs = _delta_db().SPECS
    errors = []
    for delta, names in values.items():
        if delta not in specs:
            errors.append(FieldError(f'delta_coefficients.{delta}', 'unknown_field', f'no delta {delta!r}'))
            continue
        if not isinstance(names, dict):
            errors.append(FieldError(f'delta_coefficients.{delta}', 'wrong_type', 'an object is expected'))
            continue
        known = [n for n, *_r in specs[delta]]
        for name, text in names.items():
            field = f'delta_coefficients.{delta}.{name}'
            if name not in known:
                errors.append(FieldError(field, 'unknown_field', f'{delta} has no coefficient {name!r}'))
            elif not isinstance(text, str):
                errors.append(FieldError(field, 'wrong_type', 'a text is expected'))
            else:
                why = _delta_db().problem(delta, name, text)
                if why:
                    errors.append(FieldError(field, 'not_a_choice' if name == 'delta' else 'out_of_range', why))
    if errors:
        raise ValidationFailed(errors=errors)


def _check_wall_prt(value):
    """FF-0440: the alphat wall functions divide by Prt
    (alphatWallFunctionFvPatchScalarField.C:47, alphatJayatillekeWallFunctionFvPatchScalarField.C:54)."""
    if value is None:
        return
    try:
        ok = float(value) > 0
    except (TypeError, ValueError):
        _refuse('wall_prandtl_number', 'not_a_number', f'{WALL_PRT_LABEL} must be a number, not {value!r}')
    if not ok:
        _refuse('wall_prandtl_number', 'out_of_range', f'{WALL_PRT_LABEL} must be greater than 0')


def _check_model(model, offered_keys):
    if model not in offered_keys:
        from foamflow.openfoam import v13_support
        why = v13_support.refusal_reason('model', v13_support.active_module(), f'turbulence:{model}')
        _refuse('model', 'not_a_choice',
                f'{model!r} is not a model the selector offers for this case: {", ".join(offered_keys)}'
                + (f'. {why}' if why else ''))


# ---------------------------------------------------------------------------- operations
def get(model=None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    db = coredb.CoreDB()
    offered = offered_models()
    out = shown(db)
    if model is not None:
        _check_model(model, [m['key'] for m in offered])
        out['model'] = model
        out['coefficients'] = shown_coefficients(db, model)
    key = registry_key(out['model'])
    entry = _registry().get_model(key)
    energy_on, species_on = ModelsDB.isEnergyModelOn(), ModelsDB.isSpeciesModelOn()
    out.update({
        'models': offered,
        'model_key': key,
        'simulation_type': (entry.simulation_type if entry and entry.simulation_type else 'laminar'),
        'uses_delta': bool(entry and entry.family in DELTA_FAMILIES),
        'delta_choices': list(DELTA_CHOICES),
        'coefficient_info': coefficient_info(out['model']),
        'required_fields': list(_registry().get_required_fields(key, energy_on, species_on)),
        'energy_on': energy_on,
        'species_on': species_on,
        'solver_family': solver_family(),
        'delta_coefficient_info': _delta_db().info(),
        'transient': GeneralDB.isTimeTransient(),
    })
    return out


def save(model=None, delta=None, coefficients=None, turbulence=None, raw_momentum_transport=None,
         raw_model_coeffs=None, optional=None, energy_prandtl_number=None, turbulent_schmidt_number=None,
         ou_force=None, wall_prandtl_number=None, delta_coefficients=None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.configurations import ConfigurationException
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB

    _check_text_map('optional', optional, OPTIONAL)
    fvmodels.check_group_values('ou_force', ou_force, 'ou_force')
    _check_wall_prt(wall_prandtl_number)
    _check_delta_coefficients(delta_coefficients)
    db = coredb.CoreDB()
    offered = [m['key'] for m in offered_models()]
    if model is not None:
        _check_model(model, offered)
    now = shown(db)
    model = now['model'] if model is None else model
    key = registry_key(model)
    info = registry_coefficients(model)
    _check_text_map('coefficients', coefficients, info)
    values = shown_coefficients(db, model)       # the edits as the selection builds them
    values.update(coefficients or {})
    for name, value in values.items():
        # a choice the list does not hold (the LES filter has its own rule below)
        choices = _choices(info[name])
        if choices and name != 'filter' and value not in choices:
            _refuse(f'coefficients.{name}', 'not_a_choice',
                    f'{name} must be one of {", ".join(choices)}, not {value!r}')
    opt = {**now['optional'], **(optional or {})}
    entry = _registry().get_model(key)

    try:
        _eset(db, XPATH + '/printCoeffs', 'false')  # FA-RG-3: no v13 source reads printCoeffs
        # GG-157: the default document carries the element and migrate.py adds
        # it to older ones, so a plain setValue reaches it.
        db.setValue(XPATH + '/turbulence', 'true' if (now['turbulence'] if turbulence is None else turbulence)
                    else 'false')
        _eset(db, XPATH + '/expert/rawMomentumTransport',
              now['raw_momentum_transport'] if raw_momentum_transport is None else raw_momentum_transport)
        _eset(db, XPATH + '/expert/rawModelCoeffs',
              now['raw_model_coeffs'] if raw_model_coeffs is None else raw_model_coeffs)
        for name in OPTIONAL:                     # MOD-009 / MA-019: written only when set
            if opt[name].strip() or TurbulenceModelsDB.getOptionalSetting(name, db) is not None:
                TurbulenceModelsDB.setOptionalSetting(db, name, opt[name])

        if model == 'inviscid':
            db.setValue(XPATH + '/model', 'inviscid')
            db.setValue(XPATH + '/modelKey', 'laminar')
        else:
            TurbulenceModelsDB.setModelKey(db, key)
        if entry is not None and entry.family in DELTA_FAMILIES:
            TurbulenceModelsDB.setDeltaModel(db, now['delta'] if delta is None else delta)
            for _delta, _names in (delta_coefficients or {}).items():   # FF-0443
                for _name, _text in _names.items():
                    if _text.strip() != now['delta_coefficients'][_delta][_name]:
                        _delta_db().set_value(db, _delta, _name, _text)
        if ModelsDB.isSpeciesModelOn():
            TurbulenceModelsDB.setTurbulentSchmidtNumber(
                db, now['turbulent_schmidt_number'] if turbulent_schmidt_number is None
                else turbulent_schmidt_number, SCT_LABEL)
        if key == 'dynamicLagrangian':            # FA-RL9-5
            problem = les_filter_problem(values)
            if problem:
                from foamflow.coredb.libdb import RefusedValue
                raise RefusedValue(problem, 'filter')
        for name, text in values.items():
            if TurbulenceModelsDB.getCoeffValue(key, name, db) is None:   # FF-0318: any coefficient
                # MA-015..MA-024 / FF-0318: an absent v13 coefficient is stored only once it
                # differs from the v13 default (an unchanged OK writes no default block)
                if same_coeff(text, info[name].get('default')):
                    continue
            TurbulenceModelsDB.setCoeffValue(db, key, name, text)
        if ModelsDB.isEnergyModelOn():            # FA-A09-1: eddyDiffusivity reads Prt
            TurbulenceModelsDB.setEnergyPrandtlNumber(
                db, now['energy_prandtl_number'] if energy_prandtl_number is None else energy_prandtl_number,
                PRT_LABEL)
            # FF-0440: the alphat wall functions' Prt, set only when it changes
            if wall_prandtl_number is not None and str(wall_prandtl_number).strip() != now['wall_prandtl_number']:
                TurbulenceModelsDB.setWallPrandtlNumber(db, str(wall_prandtl_number).strip(), WALL_PRT_LABEL)
        ou_written = fvmodels.save_group(db, 'ou_force', ou_force)
    except ConfigurationException as ex:
        raise PreconditionFailed(str(ex), reason='model_change_refused', cause=ex) from ex
    return {'model': model, 'model_key': key,
            'simulation_type': entry.simulation_type if entry and entry.simulation_type else 'laminar',
            'ou_force_written': ou_written}


def _text_map(names=None) -> dict:
    """JSON schema of an object of texts (closed when ``names`` is given)."""
    if names:
        return {'type': 'object', 'properties': {n: {'type': 'string'} for n in names},
                'additionalProperties': False}
    return {'type': 'object', 'additionalProperties': {'type': 'string'}}


def operations() -> list:
    ou_keys = ', '.join(['enabled'] + [s.key for s in fvmodels.specs('ou_force')])
    model_param = Param('model', 'string', required=False, nullable=True,
                        description="a key of get's `models` (registry key, or 'inviscid'); "
                                    'left out keeps the stored selection')
    return [
        Operation('models.turbulence.get', 'models', get, (model_param,), result='object',
                  errors=('validation_failed', 'no_case'),
                  description='{models, model, model_key, simulation_type, uses_delta, delta, delta_choices, '
                              'coefficients, coefficient_info, required_fields, turbulence, '
                              'raw_momentum_transport, raw_model_coeffs, optional, energy_on, '
                              'energy_prandtl_number, wall_prandtl_number, species_on, turbulent_schmidt_number, '
                              'ou_force, delta_coefficients, delta_coefficient_info, '
                              'solver_family, transient}: the Turbulence dialog as it opens, or with `model` '
                              'picked',
                  source='foamflow/view/setup/models/turbulence_dialog.py TurbulenceModelDialog._load'),
        Operation('models.turbulence.save', 'models', save,
                  (model_param,
                   Param('delta', 'string', required=False, nullable=True, choices=DELTA_CHOICES,
                         description='the LES/DES length-scale (delta) model; written only for an LES or '
                                     'DES model'),
                   Param('coefficients', 'object', required=False, nullable=True, schema=_text_map(),
                         description="{name: text}: constants of the saved model (get's coefficient_info); "
                                     'a constant left out keeps its shown value'),
                   Param('turbulence', 'boolean', required=False, nullable=True,
                         description='momentumTransport `turbulence on|off`'),
                   Param('raw_momentum_transport', 'string', required=False, nullable=True,
                         description='raw momentumTransport override (expert); empty = structured'),
                   Param('raw_model_coeffs', 'string', required=False, nullable=True,
                         description='raw <model>Coeffs override (expert); empty = the constants'),
                   Param('optional', 'object', required=False, nullable=True, schema=_text_map(OPTIONAL),
                         description='{kMin, yPlusCutOff, minWallFaceFraction} texts; empty = not written'),
                   Param('energy_prandtl_number', 'string', required=False, nullable=True,
                         description='Prt; written only with the energy model on'),
                   Param('delta_coefficients', 'object', required=False, nullable=True,
                         description="{delta: {name: text}} of the LES delta sub-dictionaries (get's "
                                     'delta_coefficient_info: deltaCoeff, the inner delta of vanDriest / '
                                     'smooth / Prandtl, Aplus, Cdelta, calcInterval, kappa, maxDeltaRatio, '
                                     "Cw); '' = not stored (the writer default); written only for an LES or "
                                     'DES model'),
                   Param('wall_prandtl_number', 'string', required=False, nullable=True,
                         description='Prt of the alphat wall functions (alphatWallFunction, '
                                     'alphatJayatillekeWallFunction; v13 default 0.85), > 0; written only with '
                                     'the energy model on'),
                   Param('turbulent_schmidt_number', 'string', required=False, nullable=True,
                         description='Sct; written only with a species model on'),
                   Param('ou_force', 'object', required=False, nullable=True,
                         description=f'the ouForce fvModel: {{{ou_keys}}} (texts; boolean enabled); written '
                                     'only when it applies to the saved model')),
                  result='object',
                  errors=('validation_failed', 'precondition_failed', 'no_case', 'persistence_failed'),
                  description='{model, model_key, simulation_type, ou_force_written}: the Turbulence '
                              "dialog's OK in one transaction; a key left out keeps the shown value",
                  writes=True, transaction='command',
                  source='foamflow/view/setup/models/turbulence_dialog.py TurbulenceModelDialog._accept'),
    ]


__all__ = ['get', 'save', 'operations', 'shown', 'offered_models', 'shown_coefficients',
           'les_filter_problem', 'same_coeff', 'case_builds_model', 'FAMILY_ORDER', 'DELTA_CHOICES']


# ---------------------------------------------------------------------------- FF-0316 / FF-0317
# A v13 model constant is a dimensioned scalar read from <model>Coeffs
# (e.g. kEpsilon.C:113 Cmu_("Cmu", this->coeffDict(), 0.09)), and kMin is read the
# same way from the RAS dictionary (RASModel.C:55); yPlusCutOff / minWallFaceFraction
# are vanDriest scalars (vanDriestDelta.C:153-160). A text that is not a number stops
# OpenFOAM while it reads the dictionary, so it is refused here with the field named.
# A batch-parameter reference ($name) is the number the run gives it, so it passes.
import math as _math
import re as _re

_PARAMETER_REF = _re.compile(r'\$[A-Za-z_]\w*')


def number_problem(label: str, text) -> str:
    """'' when ``text`` is a finite number or a $parameter, else why not."""
    t = str(text or '').strip()
    if _PARAMETER_REF.fullmatch(t):
        return ''
    try:
        value = float(t)
    except ValueError:
        return f'{label} must be a number, not {t!r}'
    if not _math.isfinite(value):
        return f'{label} must be a finite number, not {t!r}'
    return ''


def _check_numbers(model, coefficients, optional):
    errors = []
    if isinstance(optional, dict):
        for name, text in optional.items():
            if name in OPTIONAL and isinstance(text, str) and text.strip():
                why = number_problem(name, text)
                if why:
                    errors.append(FieldError(f'optional.{name}', 'not_a_number', why))
    if isinstance(coefficients, dict) and coefficients:
        if model is None:
            from foamflow.coredb import coredb
            model = stored_model(coredb.CoreDB(), [m['key'] for m in offered_models()])
        info = registry_coefficients(model)
        for name, text in coefficients.items():
            if name in info and isinstance(text, str) and str(info[name].get('type', 'float')) == 'float':
                if not text.strip() and info[name].get('optional'):
                    continue   # a blank optional coefficient is not set: the writer leaves it out
                why = number_problem(name, text)
                if why:
                    errors.append(FieldError(f'coefficients.{name}', 'not_a_number', why))
    if errors:
        raise ValidationFailed(errors=errors)


_save_any_text = save


def save(model=None, delta=None, coefficients=None, turbulence=None, raw_momentum_transport=None,  # noqa: F811
         raw_model_coeffs=None, optional=None, energy_prandtl_number=None, turbulent_schmidt_number=None,
         ou_force=None, wall_prandtl_number=None, delta_coefficients=None) -> dict:
    _check_text_map('optional', optional, OPTIONAL)
    _check_numbers(model if isinstance(model, str) else None, coefficients, optional)
    return _save_any_text(model=model, delta=delta, coefficients=coefficients, turbulence=turbulence,
                          raw_momentum_transport=raw_momentum_transport, raw_model_coeffs=raw_model_coeffs,
                          optional=optional, energy_prandtl_number=energy_prandtl_number,
                          turbulent_schmidt_number=turbulent_schmidt_number, ou_force=ou_force,
                          wall_prandtl_number=wall_prandtl_number, delta_coefficients=delta_coefficients)


save.__wrapped__ = _save_any_text


# local API review G-S1: the etag of models.turbulence.get and of models.turbulence.save is taken over the stored
# selection (get with no `model`), never over a model the caller only picked to look at
# (foamflow/commands/concurrency.py etag_of).
def _etag_value() -> dict:
    return get()


from .. import concurrency as _concurrency  # noqa: E402
_concurrency.etag_of('models.turbulence.get', _etag_value)


# T8-S6 follow-up: refuse at the point of choice. A stored ablInlet has v13 writers for U, k and
# epsilon only (atmBoundaryLayerInletVelocity, -K, -Epsilon); a model that solves omega or nuTilda
# left that inlet with no writer, refused only later at Generate (setup_api.rules boundary.type.offered).
ABL_MODEL_REFUSAL = (
    'the {label} model solves {field}, and boundary {names} is an ablInlet: OpenFOAM 13 has atmospheric '
    'boundary-layer inlets for velocity, k and epsilon only (atmBoundaryLayerInletVelocity, -K, -Epsilon), so '
    'it cannot write the {field} inlet. Accepted with a k-epsilon, laminar or k-based LES model, or after '
    'changing {names} to another inlet type.')
ABL_BLOCKING_FIELDS = ('nuTilda', 'omega')


def abl_model_refusal(model) -> str:
    """Why switching to ``model`` is refused while an ablInlet is stored ('' when it is not)."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    names = [f'"{n}"' for r in db.getRegions() for _b, n, t in db.getBoundaryConditions(r) if t == 'ablInlet']
    if not names or not isinstance(model, str):
        return ''
    entry = _registry().get_model(registry_key(model))
    fields = list(getattr(entry, 'required_fields', None) or ())
    blocking = [f for f in ABL_BLOCKING_FIELDS if f in fields]
    if not blocking:
        return ''
    return ABL_MODEL_REFUSAL.format(label=getattr(entry, 'label', model) or model, field=blocking[0],
                                    names=', '.join(names))


# FF-0834 (b), owner decision 2026-12-02: v13 has Maxwell, Giesekus, PTT and lambdaThixotropic only as laminar
# models (MomentumTransportModels/momentumTransportModels/laminar/), selected by `simulationType laminar`; a
# single-phase momentumTransport has one simulationType, so a switch to RAS / LES would silently drop the stored
# stress model (single_phase_stress.stress_model_laminar_block is then never written). Multiphase phases carry
# their own momentumTransport.<phase> and are not judged here.
STRESS_MODEL_REFUSAL = (
    'material "{material}" uses the {stress} stress model, which OpenFOAM 13 has only as a laminar model '
    '(simulationType laminar); the {label} model would drop it. Accepted after setting the material\'s Stress '
    'Model to Newtonian (Stokes) or generalised Newtonian, or with the laminar model.')
_DROPPED_STRESS_FAMILIES = ('viscoelastic', 'thixotropic')


def stress_model_refusal(model) -> str:
    """Why switching a single-phase laminar case to ``model`` is refused while a material holds a laminar-only
    stress model ('' when it is not)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.stress_model_db import StressModelDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry
    if not isinstance(model, str) or model == 'inviscid':
        return ''
    entry = _registry().get_model(registry_key(model))
    if entry is None or (getattr(entry, 'simulation_type', '') or 'laminar') == 'laminar':
        return ''
    if TurbulenceModelsDB.getSimulationType() != 'laminar':
        return ''                                  # not a switch away from laminar
    db = coredb.CoreDB()
    for rname in db.getRegions():
        # MRMP: judged per region; a multiphase region writes momentumTransport.<phase> and is not judged here
        if RegionDB.isMultiphaseRegion(rname, db) or RegionDB.getSecondaryMaterials(rname):
            continue
        mid = RegionDB.getMaterial(rname)
        stress = StressModelRegistry.instance().get(StressModelDB.getModel(mid))
        if stress is not None and stress.family in _DROPPED_STRESS_FAMILIES:
            return STRESS_MODEL_REFUSAL.format(material=MaterialDB.getName(mid), stress=stress.label,
                                               label=getattr(entry, 'label', model) or model)
    return ''


_save_before_abl_refusal = save


def save(model=None, delta=None, coefficients=None, turbulence=None, raw_momentum_transport=None,  # noqa: F811
         raw_model_coeffs=None, optional=None, energy_prandtl_number=None, turbulent_schmidt_number=None,
         ou_force=None, wall_prandtl_number=None, delta_coefficients=None) -> dict:
    why = (abl_model_refusal(model) or stress_model_refusal(model)) if model is not None else ''
    if why:
        _refuse('model', 'not_applicable', why)
    return _save_before_abl_refusal(model=model, delta=delta, coefficients=coefficients, turbulence=turbulence,
                                    raw_momentum_transport=raw_momentum_transport,
                                    raw_model_coeffs=raw_model_coeffs, optional=optional,
                                    energy_prandtl_number=energy_prandtl_number,
                                    turbulent_schmidt_number=turbulent_schmidt_number, ou_force=ou_force,
                                    wall_prandtl_number=wall_prandtl_number, delta_coefficients=delta_coefficients)


save.__wrapped__ = _save_any_text


# T9-O2 (step O): models.turbulence.save refuses at save what the writers of momentumTransport and thermophysicalTransport refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

save = _carries('models.turbulence.save', 'U-O2-MOMENTUM-TRANSPORT', 'U-O2-THERMOPHYSICAL-TRANSPORT')(save)


# R11.17 v2, FF-1119d (owner yes 2026-12-16): the single-component LAMINAR heat flux model. Default: no
# constant/thermophysicalTransport, so v13 selects unityLewisFourier (laminarThermophysicalTransportModel.C:105-116);
# 'Fourier' writes `laminar { model Fourier; }` (Fourier.C:100-146). Stored at
# validation/species_transport_rules.LAMINAR_MODEL_XPATH; read by file_written and the writer. A mixture region
# and a turbulent region do not read it.
LAMINAR_TTM_KEY = 'laminar_thermophysical_transport'
_shown_before_ff1119d = shown


def shown(db) -> dict:  # noqa: F811
    from foamflow.openfoam.validation.species_transport_rules import laminar_model
    out = _shown_before_ff1119d(db)
    out[LAMINAR_TTM_KEY] = laminar_model(db)
    return out


shown.__wrapped__ = _shown_before_ff1119d


def _check_laminar_ttm(value):
    from foamflow.openfoam.validation.species_transport_rules import LAMINAR_MODELS
    if value is not None and value not in LAMINAR_MODELS:
        _refuse(LAMINAR_TTM_KEY, 'not_a_choice',
                f"{LAMINAR_TTM_KEY} must be one of {', '.join(LAMINAR_MODELS)}, not {value!r}")


_carried_before_ff1119d = save
_save_before_ff1119d = save.__wrapped__          # the abl/stress refusal save, inside carries' transaction


def _save_with_laminar_ttm(model=None, delta=None, coefficients=None, turbulence=None,
                           raw_momentum_transport=None, raw_model_coeffs=None, optional=None,
                           energy_prandtl_number=None, turbulent_schmidt_number=None, ou_force=None,
                           wall_prandtl_number=None, delta_coefficients=None,
                           laminar_thermophysical_transport=None) -> dict:
    from foamflow.coredb import coredb
    from foamflow.openfoam.validation.species_transport_rules import set_laminar_model
    _check_laminar_ttm(laminar_thermophysical_transport)
    out = _save_before_ff1119d(model=model, delta=delta, coefficients=coefficients, turbulence=turbulence,
                               raw_momentum_transport=raw_momentum_transport, raw_model_coeffs=raw_model_coeffs,
                               optional=optional, energy_prandtl_number=energy_prandtl_number,
                               turbulent_schmidt_number=turbulent_schmidt_number, ou_force=ou_force,
                               wall_prandtl_number=wall_prandtl_number, delta_coefficients=delta_coefficients)
    if laminar_thermophysical_transport is not None:
        set_laminar_model(coredb.CoreDB(), laminar_thermophysical_transport)
    return out


save = _carries('models.turbulence.save', 'U-O2-MOMENTUM-TRANSPORT',
                'U-O2-THERMOPHYSICAL-TRANSPORT')(_save_with_laminar_ttm)
_operations_before_ff1119d = operations


def operations() -> list:  # noqa: F811
    import dataclasses
    ops = []
    for op in _operations_before_ff1119d():
        if op.id == 'models.turbulence.save':
            from foamflow.openfoam.validation.species_transport_rules import LAMINAR_MODELS
            op = dataclasses.replace(op, fn=save, params=tuple(op.params) + (
                Param(LAMINAR_TTM_KEY, 'string', required=False, nullable=True, choices=LAMINAR_MODELS,
                      description="the laminar heat flux of a single-component region (FF-1119d): "
                                  "'openfoamDefault' writes no constant/thermophysicalTransport and OpenFOAM v13 "
                                  "uses unityLewisFourier; 'Fourier' writes laminar { model Fourier; }. Read only "
                                  "for a laminar, single-component region with energy on"),))
        ops.append(op)
    return ops


operations.__wrapped__ = _operations_before_ff1119d
