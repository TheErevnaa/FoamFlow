# -*- coding: utf-8 -*-
"""Particles (DPM / Lagrangian clouds), work package S1-6 part C: the DPM /
Lagrangian Configuration dialog (``foamflow/view/setup/models/DPM/DPM_dialog.py``),
its Injection editor (``injection_dialog.py``) and the Diagnostics preview
(``dpm_preview.py``).

The dialog edits a copy of the stored particle model (a ``DPMModelProperties``
with its clouds, and the global injection list) and writes it back on OK. The
commands take that model as a plain dict: ``to_plain`` / ``from_plain`` turn
the model's dataclasses into JSON values and back, field by field from their
type hints (an enum is its value, a ``BatchableNumber`` its text -- or
``{text, default}`` for a batch parameter --, a ``PFloat`` its text, a
dict of coefficients stays a dict). ``model_schema`` states the same shape as a
JSON schema.

``models.dpm.get``                       the stored model: ``{properties, injections}``
``models.dpm.save``                      the dialog's OK, in one transaction
``models.dpm.validate``                  the Diagnostics audit of an unsaved model (nothing is kept)
``models.dpm.preview``                   the text case generation writes for a cloud (nothing is kept)
``models.dpm.injection_table.register``  an injection table file into the attached-files registry
                                         (the Injection editor's OK after Browse)
``models.dpm.injection_tables.prune``    drop the injection tables no injector names (the dialog's close)
"""
from __future__ import annotations

import dataclasses
import enum
import logging
import tempfile
import typing
from pathlib import Path

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed

logger = logging.getLogger(__name__)

V13_FRAMEWORK = 'v13Lagrangian'
INJECTION_TABLE_ROLE = 'injectionTable_'
PREVIEW_TARGETS = ('properties', 'clouds')
# DPMModelProperties attributes kept beside its dataclass fields (FF-0017,
# foamflow/base/model/DPM_model.py POST_PROCESSING_LEAVES); None = keep stored.
EXTRA_ATTRS = ('post_particle_tracks', 'post_size_distribution')


# ---------------------------------------------------------------------------- plain <-> model
def _types():
    from foamflow.base.base import BatchableNumber
    from foamflow_core.pfloat import PFloat
    return BatchableNumber, PFloat


def _hints(cls) -> dict:
    import sys
    return typing.get_type_hints(cls, vars(sys.modules[cls.__module__]))


def _model_classes():
    from foamflow.base.model.DPM_model import DPMModelProperties, Injection
    return DPMModelProperties, Injection


def to_plain(obj):
    """A model object (dataclass tree) as JSON values."""
    BatchableNumber, PFloat = _types()
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, BatchableNumber):
        return obj.text if obj.number() is None else {'text': obj.text, 'default': obj.number()}
    if isinstance(obj, PFloat):
        return obj._text
    if dataclasses.is_dataclass(obj):
        out = {f.name: to_plain(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
        if type(obj) is _model_classes()[0]:
            for attr in EXTRA_ATTRS:
                out[attr] = getattr(obj, attr, None)
        return out
    if isinstance(obj, dict):
        return {str(k): to_plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_plain(v) for v in obj]
    raise TypeError(f'{type(obj).__name__} has no plain form')


def _refuse(path, code, message, **extra):
    raise ValidationFailed(f'{path}: {message}', errors=[FieldError(path, code, f'{path}: {message}', **extra)])


def _json_value(value, path):
    """A coefficient value: a JSON scalar, list or dict (copied)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_value(v, f'{path}.{k}') for k, v in value.items()}
    if isinstance(value, list):
        return [_json_value(v, f'{path}[{i}]') for i, v in enumerate(value)]
    _refuse(path, 'wrong_type', f'{type(value).__name__} is not a JSON value')


def from_plain(tp, value, path='value'):
    """``value`` (JSON) as an object of type ``tp``; a key left out of a
    dataclass dict takes the field's default, and null stays None (a model
    value the dialog left unset is handed on as it is, so the store refuses
    it exactly as before). Refusals are ValidationFailed with the dotted path
    of the value."""
    BatchableNumber, PFloat = _types()
    if value is None:
        return None
    origin = typing.get_origin(tp)
    if origin is typing.Union:
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        return from_plain(args[0], value, path)
    if origin is list:
        (item,) = typing.get_args(tp) or (typing.Any,)
        if not isinstance(value, list):
            _refuse(path, 'wrong_type', f'expected array, got {type(value).__name__}')
        return [from_plain(item, v, f'{path}[{i}]') for i, v in enumerate(value)]
    if tp is dict or origin is dict:
        if not isinstance(value, dict):
            _refuse(path, 'wrong_type', f'expected object, got {type(value).__name__}')
        return _json_value(value, path)
    if tp is typing.Any:
        return _json_value(value, path)
    if tp is bool:
        if not isinstance(value, bool):
            _refuse(path, 'wrong_type', f'expected boolean, got {type(value).__name__}')
        return value
    if tp is str:
        if not isinstance(value, str):
            _refuse(path, 'wrong_type', f'expected string, got {type(value).__name__}')
        return value
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        try:
            return tp(value)
        except ValueError:
            _refuse(path, 'not_a_choice', f'{value!r} is not one of {[m.value for m in tp]}', reason='choice_refused')
    if tp is BatchableNumber:
        if isinstance(value, dict):
            if set(value) - {'text', 'default'} or not isinstance(value.get('text'), str):
                _refuse(path, 'wrong_type', 'expected {text, default}')
            text, default = value['text'], value.get('default')
        elif isinstance(value, str):
            text, default = value, None
        else:
            _refuse(path, 'wrong_type', f'expected string, got {type(value).__name__}')
        if text.startswith('$') and default is None:
            _refuse(path, 'not_a_number', f'batch parameter {text!r} needs a default', reason='invalid_number')
        return BatchableNumber(text, default)
    if tp is PFloat:
        if not isinstance(value, str):
            _refuse(path, 'wrong_type', f'expected string, got {type(value).__name__}')
        try:
            return PFloat(value)
        except ValueError as exc:
            _refuse(path, 'not_a_number', str(exc).strip(' -') or f'{value!r} is not a number', reason='invalid_number')
    if dataclasses.is_dataclass(tp):
        if not isinstance(value, dict):
            _refuse(path, 'wrong_type', f'expected object, got {type(value).__name__}')
        hints = _hints(tp)
        names = {f.name for f in dataclasses.fields(tp)}
        extra = set(EXTRA_ATTRS) if tp is _model_classes()[0] else set()
        unknown = sorted(set(value) - names - extra)
        if unknown:
            _refuse(f'{path}.{unknown[0]}', 'unknown_field', f'{tp.__name__} has no key {unknown[0]!r}', reason='unknown_key')
        kwargs = {}
        for f in dataclasses.fields(tp):
            if f.name in value:
                kwargs[f.name] = from_plain(hints[f.name], value[f.name], f'{path}.{f.name}')
            elif f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                _refuse(f'{path}.{f.name}', 'missing', 'is required', reason='required')
        obj = tp(**kwargs)
        for attr in extra:
            v = value.get(attr)
            if v is not None and not isinstance(v, bool):
                _refuse(f'{path}.{attr}', 'wrong_type', f'expected boolean or null, got {type(v).__name__}')
            if v is not None:
                setattr(obj, attr, v)
        return obj
    _refuse(path, 'wrong_type', f'no plain form for {tp!r}')


def properties_from_plain(value, path='properties'):
    return from_plain(_model_classes()[0], value, path)


def injections_from_plain(value, path='injections'):
    return from_plain(list[_model_classes()[1]], value, path)


_JSON_ANY = {'type': ['string', 'number', 'boolean', 'null', 'object', 'array']}


def _schema(tp, defs: dict) -> dict:
    """Every value may also be null (an unset model value, kept as None)."""
    out = _schema_of(tp, defs)
    return {'anyOf': [out, {'type': 'null'}]} if '$ref' in out or 'anyOf' in out else         {**out, 'type': [out['type'], 'null'] if isinstance(out.get('type'), str) else out.get('type')}


def _schema_of(tp, defs: dict) -> dict:
    BatchableNumber, PFloat = _types()
    origin = typing.get_origin(tp)
    if origin is typing.Union:
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        return {'anyOf': [_schema(args[0], defs), {'type': 'null'}]}
    if origin is list:
        (item,) = typing.get_args(tp) or (typing.Any,)
        return {'type': 'array', 'items': _schema(item, defs)}
    if tp is dict or origin is dict:
        return {'type': 'object', 'additionalProperties': _JSON_ANY,
                'description': 'coefficients: key -> value (a nested object for a sub-dictionary)'}
    if tp is typing.Any:
        return dict(_JSON_ANY)
    if tp is bool:
        return {'type': 'boolean'}
    if tp is str:
        return {'type': 'string'}
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {'type': 'string', 'enum': [m.value for m in tp]}
    if tp is BatchableNumber:
        return {'anyOf': [{'type': 'string', 'description': 'a number as text'},
                          {'type': 'object', 'properties': {'text': {'type': 'string'}, 'default': {'type': 'string'}},
                           'required': ['text', 'default'], 'additionalProperties': False,
                           'description': 'a batch parameter ($name) with its default value'}]}
    if tp is PFloat:
        return {'type': 'string', 'description': 'a number as text (or $parameter)'}
    if dataclasses.is_dataclass(tp):
        name = tp.__name__
        if name not in defs:
            defs[name] = None
            hints = _hints(tp)
            props = {f.name: _schema(hints[f.name], defs) for f in dataclasses.fields(tp)}
            if tp is _model_classes()[0]:
                for attr in EXTRA_ATTRS:
                    props[attr] = {'type': ['boolean', 'null'], 'description': 'null keeps the stored choice'}
            required = [f.name for f in dataclasses.fields(tp)
                        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING]
            defs[name] = {'type': 'object', 'properties': props, 'required': required,
                          'additionalProperties': False}
        return {'$ref': f'#/$defs/{name}'}
    return dict(_JSON_ANY)


def model_schema(kind: str) -> dict:
    """JSON schema of ``properties`` (kind 'properties') or ``injections``
    (kind 'injections')."""
    props_cls, inj_cls = _model_classes()
    defs: dict = {}
    root = _schema_of(props_cls if kind == 'properties' else list[inj_cls], defs)
    return {**root, '$defs': defs}


# ---------------------------------------------------------------------------- helpers
def carrier_region_name(db, region):
    """The CoreDB region a cloud's carrier_region names (DPM_dialog._carrierRegionName,
    GG-424): single-region cases store the region as '' while clouds may say 'region0'."""
    regions = list(db.getRegions())
    if region in regions:
        return region
    if region in ('', 'region0', None) and '' in regions:
        return ''
    return regions[0] if len(regions) == 1 else None


def forbidden_targets(properties) -> list:
    """(cloud name, target) of every raw block on a target OpenFOAM v13 forbids."""
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    registry = LagrangianRegistry()
    return [(cloud.name, block.target_file) for cloud in properties.clouds for block in cloud.raw_blocks
            if registry.is_forbidden_target(block.target_file)]


def forbidden_message(target: str) -> str:
    return f"Target file '{target}' is a legacy DPM target and is forbidden in OpenFOAM v13."


# ---------------------------------------------------------------------------- operations
def get() -> dict:
    from ..transaction import require_case
    from foamflow.base.model.DPM_model import DPMModelManager
    require_case()
    return {'properties': to_plain(DPMModelManager.properties()),
            'injections': to_plain(DPMModelManager.injections())}


def save(properties: dict, injections: list = None) -> dict:
    """DPMDialog.accept_data: refuse a raw block on a forbidden target, then
    write the model (and the injection list; left out = keep the stored one)."""
    from foamflow.coredb import coredb
    from foamflow.base.model.DPM_model import DPMModelManager; from .dpm_option_checks import refuse_parcel_options  # T8-S10 RX2-008/009
    props = properties_from_plain(properties)
    injs = injections_from_plain(injections) if injections is not None else None
    bad = forbidden_targets(props) or refuse_parcel_options(props)
    if bad:
        cloud, target = bad[0]
        raise PreconditionFailed(forbidden_message(target), reason='forbidden_target', cloud=cloud, target=target)
    db = coredb.CoreDB()
    DPMModelManager.updateDPMModel(db, props, injs)
    return {'enabled': props.enabled, 'clouds': [c.name for c in props.clouds],
            'injections': None if injs is None else [i.name for i in injs]}


def validate(properties: dict) -> dict:
    """DPMDialog.run_diagnostics_audit: the v13 validation of the model stored
    in a transaction that is rolled back, then the cloud-level checks."""
    from foamflow.coredb import coredb
    from foamflow.coredb.coredb import Cancel
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    from foamflow.openfoam.v13.services.lagrangian_validation_service import LagrangianValidationService
    props = properties_from_plain(properties)
    registry = LagrangianRegistry()
    errors = []
    try:
        with coredb.CoreDB() as db:
            DPMModelManager.updateDPMModel(db, props)
            errors = LagrangianValidationService.validate_config()
            raise Cancel()
    except Cancel:
        pass
    except Exception as e:  # noqa: BLE001 -- shown as a validation line, as the dialog did
        errors.append(f"Validation error: {e}")
    warnings = []
    for cloud in props.clouds:
        for block in cloud.raw_blocks:
            if registry.is_forbidden_target(block.target_file):
                warnings.append(f"CRITICAL WARNING: Target file {block.target_file} is forbidden in v13.")
        cloud_meta = registry.get_cloud_types().get(cloud.cloud_type, {})
        for rf in cloud_meta.get("required_fields", []):
            if not any(f.name == rf for f in cloud.fields):
                errors.append(f"Error: Missing required field '{rf}' for cloud '{cloud.name}'")
    return {'errors': list(errors), 'warnings': warnings}


def _writers_for(target: str, properties, cloud, rname: str) -> list:
    """The writer objects case generation uses for ``target`` and ``cloud``
    ('properties': the cloud's own dictionaries; 'clouds': the constant/clouds list)."""
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.base.model.model import DPMParticleType
    from foamflow.openfoam import case_generator as cg

    def is_v13(c):
        return getattr(c, 'framework', '') == V13_FRAMEWORK

    clouds = list(properties.clouds or [])
    legacy = [c for c in clouds if not is_v13(c)]
    if target == 'clouds':
        if len(legacy) > 1 and DPMModelManager.particleType() == DPMParticleType.DENSE:
            return [cg.DenseCloudList(rname, [c.name for c in legacy])]
        return []
    if is_v13(cloud):
        twoWay = cloud.coupling_mode == 'twoWayFvModel'
        return [cg.LagrangianModelsDict(rname, cloud),
                cg.LagrangianPhysicalProperties(rname, cloud),
                cg.LagrangianSchemesDict(rname, cloud, twoWay),
                cg.LagrangianSolutionDict(rname, cloud, twoWay)]
    if len(legacy) > 1:
        return [cg.CloudProperties(rname, cloud=cloud)]
    return [cg.CloudProperties(rname)]


def _render(writers, tmp: Path) -> str:
    parts = []
    for writer in writers:
        writer.build()
        writer._casePath = tmp      # where the generator would write, under the temporary folder
        writer.write()
        path = writer.fullPath()
        rel = path.relative_to(tmp).as_posix()
        if path.exists():
            text = path.read_text(encoding='utf-8')
        else:
            text = '// (empty: this file is not written)\n'
        parts.append(f'// ---- {rel} ----\n{text}' if len(writers) > 1 else text)
    return '\n'.join(parts)


def preview_text(properties, cloud, rname: str, target: str) -> str:
    """The text case generation writes for ``target`` of ``cloud`` (model
    objects; may hold unsaved edits). The settings are stored in a transaction
    that is always rolled back; errors come back as a comment line."""
    from foamflow.coredb import coredb
    from foamflow.coredb.coredb import Cancel
    from foamflow.base.model.DPM_model import DPMModelManager

    if properties is None or cloud is None:
        return ''
    if not properties.enabled:
        return '// Particles are off: no particle files are written.\n'
    text = ''
    try:
        with tempfile.TemporaryDirectory(prefix='ff_dpm_preview_') as tmp:
            with coredb.CoreDB() as db:
                DPMModelManager.updateDPMModel(db, properties)
                writers = _writers_for(target, properties, cloud, rname)
                if writers:
                    text = _render(writers, Path(tmp))
                elif target == 'clouds':
                    text = ('// Not written for this case: the clouds are listed '
                            'in constant/fvModels.\n')
                raise Cancel()
    except Cancel:
        pass
    except Exception as exc:  # noqa: BLE001 - any writer failure is shown in the preview
        logger.warning('DPM preview failed for %s', target, exc_info=True)
        return f'// Could not build the preview: {exc}\n'
    return text


def preview(properties: dict, cloud: int, target: str) -> dict:
    """DPMDialog.update_single_file_preview for the cloud at index ``cloud``."""
    from foamflow.coredb import coredb
    props = properties_from_plain(properties)
    if not 0 <= cloud < len(props.clouds):
        raise NotFound(f'no cloud at index {cloud}', field='cloud', reason='unknown_cloud')
    obj = props.clouds[cloud]
    rname = carrier_region_name(coredb.CoreDB(), obj.carrier_region)
    return {'cloud': obj.name, 'region': rname or '', 'target': target,
            'text': preview_text(props, obj, rname or '', target)}


def register_injection_table(path: str, target: str = None) -> dict:
    """InjectionDialog._registerLookupTableFile: register the table under
    ``target`` (default: a case-local name no other attached file holds)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    from foamflow.openfoam.constant.external_attachments import injection_table_target
    source = Path(path)
    db = coredb.CoreDB()
    target = target or injection_table_target(source, SpeciesCombustionModelDB.getExternalDataFiles(db))
    SpeciesCombustionModelDB.setExternalDataFile(INJECTION_TABLE_ROLE + target, str(source), target, db)
    return {'role': INJECTION_TABLE_ROLE + target, 'target': target, 'source': str(source)}


def prune_injection_tables() -> dict:
    """DPM_dialog._pruneOrphanInjectionTables (AJ AT P1-02): take out of the
    attached-files registry every injection table no saved injector names."""
    from foamflow.coredb import coredb
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    from foamflow.openfoam.constant.external_attachments import INJECTION_TABLE_ROLE_PREFIX
    injections = list(DPMModelManager.injections() or [])
    for cloud in (DPMModelManager.properties().clouds or []):
        injections.extend(cloud.injections or [])
    named = set()
    for injection in injections:
        table = getattr(getattr(injection, 'injector', None), 'lookupTableInjection', None)
        name = str(getattr(table, 'inputFile', '') or '').strip()
        if name:
            named.add(name)
    orphans = [role for role, info in SpeciesCombustionModelDB.getExternalDataFiles().items()
               if role.startswith(INJECTION_TABLE_ROLE_PREFIX) and info.get('target') not in named]
    if orphans:
        db = coredb.CoreDB()
        for role in orphans:
            SpeciesCombustionModelDB.removeExternalDataFile(role, db)
    return {'removed': orphans}


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/DPM/'
    props_param = Param('properties', 'object', schema=model_schema('properties'),
                        description='the particle model: {enabled, default_coupling, clouds: [cloud], '
                                    'carrier_solver, post_particle_tracks, post_size_distribution}; a key left '
                                    'out takes the model default')
    return [
        Operation('models.dpm.get', 'models', get, (), result='object', errors=('no_case',),
                  description='{properties, injections}: the stored particle model as the dialog opens with it',
                  source=src + 'DPM_dialog.py DPMDialog.__init__ (DPMModelManager.properties/injections)'),
        Operation('models.dpm.save', 'models', save,
                  (props_param,
                   Param('injections', 'array', required=False, nullable=True, schema=model_schema('injections'),
                         description='the global injection list; left out or null keeps the stored one')),
                  result='object', errors=('validation_failed', 'precondition_failed', 'no_case',
                                           'persistence_failed'),
                  description='{enabled, clouds, injections}: the dialog OK in one transaction; a raw block on a '
                              'forbidden target is refused (precondition_failed, reason forbidden_target)',
                  writes=True, transaction='command', source=src + 'DPM_dialog.py DPMDialog.accept_data'),
        Operation('models.dpm.validate', 'models', validate, (props_param,), result='object',
                  errors=('validation_failed', 'no_case'),
                  description='{errors, warnings}: the Diagnostics audit of an unsaved model; nothing is kept',
                  source=src + 'DPM_dialog.py DPMDialog.run_diagnostics_audit'),
        Operation('models.dpm.preview', 'models', preview,
                  (props_param,
                   Param('cloud', 'integer', description='index of the cloud in properties.clouds'),
                   Param('target', 'string', choices=PREVIEW_TARGETS,
                         description="'properties' (the cloud's own dictionaries) or 'clouds' (constant/clouds)")),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description='{cloud, region, target, text}: what case generation writes; nothing is kept',
                  source=src + 'DPM_dialog.py DPMDialog.update_single_file_preview, dpm_preview.previewText'),
        Operation('models.dpm.injection_table.register', 'models', register_injection_table,
                  (Param('path', 'string', kind='path', description='the injection table file'),
                   Param('target', 'string', required=False, nullable=True,
                         description='case-local name under constant/; left out picks a free one')),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{role, target, source}: the table registered as an attached data file',
                  writes=True, transaction='command',
                  source=src + 'injection_dialog.py InjectionDialog._registerLookupTableFile'),
        Operation('models.dpm.injection_tables.prune', 'models', prune_injection_tables, (), result='object',
                  errors=('no_case', 'persistence_failed'),
                  description='{removed}: injection tables no saved injector names are taken out of the '
                              'attached-files registry',
                  writes=True, transaction='command', source=src + 'DPM_dialog.py _pruneOrphanInjectionTables'),
    ]

# Control names: parcelTypeIdEdit is ``properties`` constantProperties
# ``parcelTypeId``; the injection dialog's innerRadius, numberOfParticlesPerPoint
# and pointParticleVelocity_x, pointParticleVelocity_y, pointParticleVelocity_z
# (``particleVelocity`` of a point injection) are ``injections`` entries.


# ---- Step 4 S2 phase 2 (owner Q3, a fault): v13 required dense coefficients ---------------------------
# A dense cloud whose collision model reads a coefficient OpenFOAM 13 reads with no default (Young's
# modulus, Poisson's ratio, friction coefficient for DEM; the MPPIC packing / damping / isotropy
# coefficients its models use) is refused when the coefficient is blank or absent, before anything is
# written: the rule and the v13 citations are cloud_properties.missingDenseCoefficients. Appended so no
# register-cited line moves.
_save_without_required_coefficients = save


def save(properties: dict, injections: list = None) -> dict:  # noqa: F811 - see above
    from foamflow.openfoam.constant.cloud_properties import missingDenseCoefficients
    props = properties_from_plain(properties)
    errors = []
    if props.enabled:
        for i, cloud in enumerate(props.clouds):
            errors += [FieldError(f'properties.clouds[{i}].physical_properties.{key}', 'empty',
                                  f'{cloud.name}: {message}')
                       for key, message in missingDenseCoefficients(props, cloud)]
    if errors:
        raise ValidationFailed(' '.join(e['message'] for e in errors), errors=errors)
    return _save_without_required_coefficients(properties, injections)


save.__wrapped__ = _save_without_required_coefficients


# ---- FF-0510 (2026-11-21): a stored v13 boundary type the editor does not offer --------------------
# A v13 cloud's field boundary entry (0/Lagrangian/<cloud>/<field> boundaryField) whose type is not one
# of the OpenFOAM 13 Lagrangian patch types the editor offers (resources/configurations/
# openfoam_v13_lagrangian_options.yaml v13_patch_interactions: escapeVelocity, stickVelocity,
# reboundVelocity, calculated; e.g. a stored `rebound`, which v13 does not have -- it has
# reboundVelocity, reboundVelocityLagrangianPatchVectorField.H:85) was shown as the first offered type,
# so an unchanged OK wrote escapeVelocity. The dialog now keeps and flags it; this save refuses it with
# what to choose (same rule as FF-0433 for the pair models). Appended so no cited line moves.
def offered_patch_types() -> list:
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    return [i['keyword'] for i in LagrangianRegistry().get_v13_patch_interactions()]


def unknown_patch_type_text(type_name: str, offered: list = None) -> str:
    offered = offered_patch_types() if offered is None else offered
    return (f"'{type_name}' is not an OpenFOAM 13 Lagrangian patch type; OpenFOAM 13 stops on it. "
            f"Choose one of: {', '.join(offered)}.")


def unknown_patch_types(props) -> list:
    """(cloud index, field index, entry index, cloud, field, entry) of each v13 boundary entry whose type
    is not offered."""
    offered = set(offered_patch_types())
    found = []
    for ci, cloud in enumerate(props.clouds or []):
        if getattr(cloud, 'framework', '') != 'v13Lagrangian':
            continue
        for fi, field in enumerate(cloud.fields or []):
            for ei, entry in enumerate(field.boundary_entries or []):
                if str(entry.get('type', '')) not in offered:
                    found.append((ci, fi, ei, cloud, field, entry))
    return found


_save_keeping_unknown_patch_types = save


def save(properties: dict, injections: list = None) -> dict:  # noqa: F811 - see above
    props = properties_from_plain(properties)
    errors = []
    if props.enabled:
        offered = offered_patch_types()
        for ci, fi, ei, cloud, field, entry in unknown_patch_types(props):
            path = f'properties.clouds[{ci}].fields[{fi}].boundary_entries[{ei}].type'
            errors.append(FieldError(path, 'not_a_choice',
                                     f"{cloud.name}: field {field.name}, patch {entry.get('patch', '')}: "
                                     + unknown_patch_type_text(str(entry.get('type', '')), offered)))
    if errors:
        raise ValidationFailed(' '.join(e['message'] for e in errors), errors=errors)
    return _save_keeping_unknown_patch_types(properties, injections)


save.__wrapped__ = _save_keeping_unknown_patch_types


# ---- T8-S5 (2026-11-23): the cloud rules at save, not only at generation --------------------------
# P-RF1 the energy / species dependency, P1/P2 the carrier solver a v13 cloud type couples to, P3 every
# v13 Lagrangian model coefficient the options yaml marks required. The rules are
# lagrangian_validation_service.cloud_rule_errors (generation runs the same ones through validate_config).
# They are judged on the store as this save leaves it (the carrier solver follows the saved model), and a
# refusal rolls the whole command back. Appended so no cited line moves.
_save_without_cloud_rules = save


def save(properties: dict, injections: list = None) -> dict:  # noqa: F811 - see above
    from foamflow.openfoam.v13.services.lagrangian_validation_service import (
        carrier_solver_module, cloud_rule_errors)
    result = _save_without_cloud_rules(properties, injections)
    props = properties_from_plain(properties)
    rules = cloud_rule_errors(props, carrier_solver_module())
    if rules:
        errors = [FieldError(path, code, message) for _i, path, code, message in rules]
        raise ValidationFailed(' '.join(e['message'] for e in errors), errors=errors)
    return result


save.__wrapped__ = _save_without_cloud_rules


# ---- T9-W3: models.dpm.offered, the cloud types and submodels the carrier module accepts ----------
# Read from the v13 support table (kind cloud_type) by commands/models/v13_cloud_support; the DPM
# dialog's Cloud Type combo shows this answer. Appended so no cited line moves.
_operations_before_t9_w3 = operations


def operations() -> list:  # noqa: F811 - see above
    from .v13_cloud_support import operation
    return [*_operations_before_t9_w3(), operation()]


operations.__wrapped__ = _operations_before_t9_w3


# T9-O2 (step O): op-level carrier of U-O2-CLOUD-PROPERTIES: a cloud the constant/<cloud>Properties writer
# refuses (constant/cloud_properties.py) is refused by this save itself, with the writer's text, and nothing
# is kept (commands/writer_save_rules.py).
from ..save_rules import carries as _carries  # noqa: E402

save = _carries('models.dpm.save', 'U-O2-CLOUD-PROPERTIES')(save)


# ---- FF-0727 (step Z0C, 2026-11-28): an injection with no size distribution type ---------------------
# from_plain hands a null enum on as None (see its docstring), so an injection whose
# diameterDistribution.type was null (or whose diameterDistribution was null) reached the store and the
# write died inside it with "'NoneType' object has no attribute 'value'" (persistence_failed, no reason).
# OpenFOAM 13 has no default for it: distributionNew.C:39 looks the `type` up (MUST_READ) and the injection
# reads sizeDistribution as a required sub-dictionary (PatchInjection.C:102). Refused here with the path,
# the reason and the choices, before anything is written. Appended so no cited line moves.
_save_without_size_distribution_check = save


def size_distribution_choices_text() -> str:
    from foamflow.base.model.model import DPMDiameterDistribution
    return (f"choose one of: {', '.join(m.value for m in DPMDiameterDistribution)} "
            "('uniform' is the OpenFOAM 13 uniform distribution between minDiameter and maxDiameter; "
            "'fixedValue' writes one fixed diameter)")


def missing_size_distributions(properties, injections) -> list:
    """FieldError for each injection (per cloud and global) with no size distribution type."""
    errors = []
    lists = [(f'properties.clouds[{ci}].injections', c.get('injections'))
             for ci, c in enumerate((properties or {}).get('clouds') or []) if isinstance(c, dict)]
    lists.append(('injections', injections))
    for base, items in lists:
        if not isinstance(items, list):
            continue
        for i, inj in enumerate(items):
            if not isinstance(inj, dict) or 'diameterDistribution' not in inj:
                continue                                     # left out: the model default (from_plain)
            dd = inj['diameterDistribution']
            if dd is None or (isinstance(dd, dict) and 'type' in dd and dd['type'] is None):
                path = f'{base}[{i}].diameterDistribution' + ('' if dd is None else '.type')
                errors.append(FieldError(path, 'missing',
                                         f"injection {inj.get('name', i)!s}: no size distribution type; "
                                         + size_distribution_choices_text() + '.', reason='required'))
    return errors


def save(properties: dict, injections: list = None) -> dict:  # noqa: F811 - see above
    errors = missing_size_distributions(properties, injections)
    if errors:
        raise ValidationFailed(' '.join(e['message'] for e in errors), errors=errors)
    return _save_without_size_distribution_check(properties, injections)


save.__wrapped__ = _save_without_size_distribution_check


# ---- R11.19 D-POS (2026-12-17): a point injection's positions file must be readable at save ----------
# The save imports the points of positionsCsvFile into the injection (DPM_model.importPointInjectionPositions),
# so the project carries them to any PC. A file that cannot be read at save (missing, or no (x y z) entries)
# is refused here with the path, before anything is written: the project would otherwise hold only a path
# and Generate would have no points (ManualInjection.C:43-53 reads the positions file MUST_READ).
# Appended so no cited line moves.
_save_without_positions_file_check = save


def unreadable_positions_files(properties, injections) -> list:
    """FieldError for each injection (per cloud and global) whose positionsCsvFile cannot be read."""
    from foamflow.base.model.DPM_model import readPositionsFile
    errors = []
    lists = [(f'properties.clouds[{ci}].injections', c.get('injections'))
             for ci, c in enumerate((properties or {}).get('clouds') or []) if isinstance(c, dict)]
    lists.append(('injections', injections))
    for base, items in lists:
        if not isinstance(items, list):
            continue
        for i, inj in enumerate(items):
            injector = inj.get('injector') if isinstance(inj, dict) else None
            point = injector.get('pointInjection') if isinstance(injector, dict) else None
            path = point.get('positionsCsvFile') if isinstance(point, dict) else None
            path = path.strip() if isinstance(path, str) else ''    # a wrong type is the schema's refusal
            if not path or readPositionsFile(path):
                continue
            errors.append(FieldError(
                f'{base}[{i}].injector.pointInjection.positionsCsvFile', 'not_found',
                f"injection {inj.get('name', i)!s}: the positions file '{path}' cannot be read (missing, or no "
                "(x y z) entries); its points are imported into the project at save. Give a file that exists "
                "(absolute, or relative to the project folder; an OpenFOAM vectorField or x,y,z CSV), or list the "
                "points in pointInjection.positions and leave positionsCsvFile empty.", reason='file_not_found'))
    return errors


def save(properties: dict, injections: list = None) -> dict:  # noqa: F811 - see above
    errors = unreadable_positions_files(properties, injections)
    if errors:
        raise ValidationFailed(' '.join(e['message'] for e in errors), errors=errors)
    return _save_without_positions_file_check(properties, injections)


save.__wrapped__ = _save_without_positions_file_check
