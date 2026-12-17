# -*- coding: utf-8 -*-
"""Rules of the Function Object monitor dialog (``solution/monitors/function_object_dialog.py``,
work package S4-5), as plain functions the dialog and the operations share.

The dialog's state travels as a values dict in the command's shape
(:func:`values_of`): texts as typed, the option groups as text dicts
(``options.py``). :func:`save` checks in the dialog's order with its texts
(raising ``rules.Refused``) and stores the monitor.
"""
from __future__ import annotations

import copy

from . import options as opt
from .rules import Refused, name_refusal

CUSTOM_KEY = 'custom'
AVERAGE_KEY = 'fieldAverage'
STREAMLINE_KEY = 'streamLine'  # R2-fix5 GFOS MA-040
RIGID_BODY_FORCES_KEY = 'rigidBodyForces'
AGE_KEY = 'age'
MIN_MAX_KEY = 'fieldMinMax'  # FA-RH2-8
MIN_MAX_MODES = (('magnitude', 'Magnitude'), ('component', 'Each component'))
AGE_EXECUTE = (('timeStep', 'Every Write Interval steps'), ('writeTime', 'At write time'))
CLOUD_SELECTIONS = (('patch', 'Patch'), ('faceZone', 'Face Zone'), ('faceSet', 'Face Set'))


def _registry():
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    return get_function_object_registry()


# --------------------------------------------------------------------------- choices
def functions(initial_key: str = None, rigid=None) -> list:
    """[(text, key)] the Function combo offers; ``initial_key`` (a stored monitor's) is always kept.
    ``rigid``: the any-rigid-bodies check (``rules.any_rigid_bodies`` when None)."""
    from foamflow.openfoam.function_objects import cloud_reports
    from foamflow.openfoam.function_objects.module_offer import isOffered  # FA-RH-9, FA-A29-3, FA-A29-4
    from .rules import any_rigid_bodies
    rigid = rigid or any_rigid_bodies
    registry = _registry()
    # the cloud reports are listed after the rest: they sort first by category, and a new
    # monitor must not open on a report that needs a cloud the case may not have (w3p4)
    specs = sorted(registry.by_workflow('monitor'), key=lambda s: s.key in cloud_reports.CLOUD_GROUP_KEYS)
    out = []
    for spec in specs:
        if not spec.writer_functions.get('monitor') or spec.gui.monitor_action:  # a dedicated dialog's key
            continue
        if spec.key == RIGID_BODY_FORCES_KEY and spec.key != initial_key and not rigid():
            continue  # GG-265: offered while the mesh motion is Rigid Body Dynamics
        if spec.key != initial_key and not isOffered(spec.key):
            continue  # offered only where OpenFOAM 13 can run it (a stored monitor keeps its own entry)
        if spec.key != CUSTOM_KEY:
            out.append((spec.display_name, spec.key))
    # last, so it is never the default a new monitor opens on (w3p4)
    out.append((registry.get(CUSTOM_KEY).display_name, CUSTOM_KEY))
    return out


def display_name(key: str) -> str:
    return _registry().get(key).display_name


def description(key: str) -> str:
    return _registry().get(key).description


def available_fields() -> list:
    """[(text, solver field name)] of the field picker; P-RMEX-23: static p beside p_rgh."""
    import logging
    from foamflow.openfoam.solver_field import getSolverFieldName, reportFields
    try:
        return [(field.text, getSolverFieldName(field)) for field in reportFields()]
    except Exception:
        logging.getLogger(__name__).exception('Failed to load available fields, falling back to defaults')
        return [(name, name) for name in ('p', 'U', 'T')]


def expressions() -> list:
    """[(name, id)] of the saved expressions the field picker offers."""
    from foamflow.base.expression.expression import ExpressionManager
    return [(e.name, str(e.uuid)) for e in ExpressionManager.getExpressions()]


def regions() -> list:
    """[(text, region)]; FA-RH2-7: no blank choice on a multi-region case (no region is region0)."""
    from foamflow.coredb import coredb
    names = list(coredb.CoreDB().getRegions()) if coredb.loaded() else []
    return ([('', '')] if len(names) <= 1 else []) + [(r or 'Default Region', r) for r in names]


def custom_types() -> list:
    from foamflow.openfoam.function_objects.custom import V13_FUNCTION_OBJECT_TYPES
    return list(V13_FUNCTION_OBJECT_TYPES)


def starters(group: str = '') -> list:
    from foamflow.openfoam.function_objects.custom import STARTERS
    from foamflow.openfoam.function_objects.module_offer import isStarterOffered  # FA-RH2-6
    return sorted((n for n in STARTERS if isStarterOffered(n) and group in ('', _group_of(n))), key=str.lower)


def starter(name: str) -> tuple:
    """(type, entries) of a v13 template."""
    from foamflow.openfoam.function_objects.custom import STARTERS
    return STARTERS[name]


def cloud_names() -> list:
    from foamflow.openfoam.function_objects import cloud_reports
    return list(cloud_reports.v13CloudNames())


def rigid_bodies(region) -> dict:
    from foamflow.openfoam.function_objects.rigid_body_forces import rigidBodies
    return rigidBodies(region or '')


def needs(key: str, cloud_selection: str = 'patch') -> tuple:
    """(needs patches, needs fields) of ``key``."""
    spec = _registry().get(key)
    needs_patches = 'patches' in spec.required_inputs or 'patch' in spec.required_inputs
    needs_fields = 'fields' in spec.required_inputs or 'field' in spec.required_inputs
    if key == 'cloudSurfaceDistribution':  # GG-796: a patch only when the faces are selected by patch
        needs_patches = cloud_selection == 'patch'
    return needs_patches, needs_fields


def own_cadence(key: str, age_execute: str = 'timeStep') -> bool:
    """These write at writeTime or their own cadence: the Write Control row does not apply."""
    from foamflow.openfoam.function_objects import cloud_reports
    return (key in (CUSTOM_KEY, AVERAGE_KEY) or key in cloud_reports.CLOUD_GROUP_KEYS
            or (key == AGE_KEY and age_execute == 'writeTime'))


def default_fields(key: str) -> str:
    from foamflow.openfoam.function_objects import cloud_reports
    from foamflow.openfoam.function_objects.registry import DEFAULT_FIELDS
    return 'd' if key in cloud_reports.FIELD_KEYS else DEFAULT_FIELDS.get(key, 'p')


def words(text: str) -> list:
    return [item for item in str(text or '').replace(',', ' ').split() if item]


# --------------------------------------------------------------------------- read
def cloud_defaults() -> dict:
    from foamflow.openfoam.function_objects import cloud_reports
    names = cloud_names()
    return {'cloud': names[0] if names else '', 'selection': 'patch', 'selection_name': '', 'weight_fields': '',
            'n_bins': cloud_reports.DEFAULT_N_BINS, 'set_format': cloud_reports.SET_FORMATS[0],
            'operation': cloud_reports.OPERATIONS[0], 'write_location': False, 'write_time': False}


def cloud_values(key: str, options: dict) -> dict:
    from foamflow.openfoam.function_objects import cloud_reports
    out = cloud_defaults()
    if key not in cloud_reports.CLOUD_GROUP_KEYS:
        return out
    options = {**cloud_reports.defaultOptions(key), **(options or {})}
    cloud = str(options.get('cloud') or '')
    out.update(cloud=cloud or out['cloud'], selection=options.get('selection', 'patch'),
               selection_name=str(options.get('selectionName') or ''),
               weight_fields=str(options.get('weightFields') or ''),
               n_bins=int(options.get('nBins', cloud_reports.DEFAULT_N_BINS)),
               set_format=options.get('setFormat', cloud_reports.DEFAULT_SET_FORMAT),
               operation=options.get('operation', cloud_reports.DEFAULT_OPERATION),
               write_location=bool(options.get('writeLocation')),
               write_time=options.get('writeControl', '') == 'writeTime')
    return out


def read_cloud(key: str, values: dict) -> dict:
    from foamflow.openfoam.function_objects import cloud_reports
    v = {**cloud_defaults(), **(values or {})}
    options = {'cloud': str(v['cloud']).strip()}
    if key in cloud_reports.FIELD_KEYS:
        options['weightFields'] = str(v['weight_fields']).strip()
    if key == 'cloudSurfaceDistribution':
        options['selection'] = v['selection']
        options['selectionName'] = str(v['selection_name']).strip()
    if key in cloud_reports.DISTRIBUTION_KEYS:
        options['nBins'] = int(v['n_bins'])
        options['setFormat'] = v['set_format']
    if key == 'LagrangianFieldValue':
        options['operation'] = v['operation']
        options['writeLocation'] = bool(v['write_location'])
    options['writeControl'] = 'writeTime' if v['write_time'] else ''
    return options


def age_values(options: dict) -> dict:
    options = options or {}
    return {'execute_control': options.get('executeControl', 'timeStep'), 'n_corr': int(options.get('nCorr', 10)),
            'diffusion': bool(options.get('diffusion', True))}


def values_of(data) -> dict:
    """What the dialog shows for ``data`` (a FunctionObjectMonitorConfiguration), in the command's shape."""
    key, o = data.functionObjectKey, data.options or {}
    base = data.monitorBase
    cadence = o.get('cadence') or {}
    choices = [r for _t, r in regions()]
    region = data.region if data.region in choices else (choices[0] if choices else '')
    custom = {'type': o['type'] if o.get('type') else (custom_types() or [''])[0], 'entries': o.get('entries', '')}
    patches = list(data.patches)
    bodies = rigid_bodies(region)
    body = ''
    if bodies:
        body = o['body'] if key == RIGID_BODY_FORCES_KEY and o.get('body') in bodies else next(iter(bodies))
    if key == RIGID_BODY_FORCES_KEY and not patches:
        patches = list(bodies.get(body, []))
    fields = ' '.join(data.fields)
    if needs(key, cloud_values(key, o)['selection'])[1] and not fields.strip():
        fields = default_fields(key)
    return {
        'function_object': key, 'name': base.name,
        'write_interval': f"{cadence['interval']:g}" if cadence.get('interval') else base.writeInterval,
        'write_control': cadence.get('control', 'timeStep'),
        'cadence': opt.advanced_values('generic', cadence),
        'region': region, 'patches': patches, 'fields': fields, 'expression_refs': list(data.expressionRefs),
        'custom': custom,
        'average': {**opt.average_values(o if key == AVERAGE_KEY else {}),
                    'prime2_mean': bool(o.get('prime2Mean')) if key == AVERAGE_KEY else False},
        'min_max_mode': o.get('mode', 'magnitude') if key == MIN_MAX_KEY else 'magnitude',
        'streamline': opt.streamline_values(o if key == STREAMLINE_KEY else {}),
        'rigid_body': body,
        'age': age_values(o if key == AGE_KEY else {}),
        'cloud': cloud_values(key, o),
        'generic': opt.generic_values(key, o),
    }


def new(key: str = None):
    """A new function object monitor as the dialog opens it (the first offered key when none is given)."""
    from foamflow.base.monitor.monitor import MonitorManager
    return MonitorManager.newFunctionObjectMonitor(key or functions()[0][1])


# --------------------------------------------------------------------------- checks
def fields_refusal_of(key: str, fields: list, needs_fields: bool, region, expression_refs) -> str:
    """Why OK must not save these fields / this region, or ''."""
    from foamflow.openfoam.function_objects.registry import fields_refusal, region_refusal
    if needs_fields and not fields:
        return 'Enter Fields.'
    message = (fields_refusal(key, fields) if needs_fields else '') or region_refusal(key, region)
    if message or key != MIN_MAX_KEY or not fields:
        return message
    # W4 MON-EXPR P-RMEX-22: a fieldMinMax monitor on a field the run cannot read is refused
    from types import SimpleNamespace
    from foamflow.services.results_api.monitors import _min_max_refusal
    exc = _min_max_refusal(SimpleNamespace(functionObjectKey=key, fields=fields,
                                           expressionRefs=list(expression_refs or []), region=region or ''))
    return str(exc) if exc is not None else ''


def _options(key: str, v: dict, patches, fields) -> dict:
    from foamflow.openfoam.function_objects import cloud_reports, generic_fo
    from foamflow.openfoam.function_objects.custom import customRefusal
    from foamflow.openfoam.function_objects.rigid_body_forces import rigidBodyForcesRefusal
    custom = v.get('custom') or {}
    options = {'type': custom.get('type', ''), 'entries': custom.get('entries', '')} if key == CUSTOM_KEY else {}
    try:
        if key == AVERAGE_KEY:
            average = dict(v.get('average') or {})
            prime2 = average.pop('prime2_mean', False)
            options = opt.read_average(average)
            if prime2:
                options['prime2Mean'] = True
        elif key == STREAMLINE_KEY:
            options = opt.read_streamline(v.get('streamline'))
        elif key == MIN_MAX_KEY and v.get('min_max_mode') == 'component':
            options = {'mode': 'component'}  # FA-RH2-8: magnitude is the default and is not stored
    except ValueError as e:
        raise Refused(str(e)) from e
    if key == CUSTOM_KEY and (refusal := customRefusal(options)):
        raise Refused(refusal, 'custom')
    if key == AGE_KEY:  # GG-353
        age = {**age_values({}), **(v.get('age') or {})}
        options = {'executeControl': age['execute_control'], 'nCorr': int(age['n_corr']),
                   'diffusion': bool(age['diffusion'])}
    if key in cloud_reports.CLOUD_GROUP_KEYS:  # GG-796
        options = read_cloud(key, v.get('cloud'))
        if refusal := cloud_reports.cloudReportRefusal(key, options, patches, fields):
            raise Refused(refusal, 'cloud')
    if generic_fo.isGenericKey(key):  # BFS-083 / BFS-084
        options = opt.read_generic(key, v.get('generic'))
        if refusal := generic_fo.genericRefusal(key, options):
            raise Refused(refusal, 'generic')
    if key == RIGID_BODY_FORCES_KEY:  # GG-265
        options = {'body': v.get('rigid_body') or ''}
        if refusal := rigidBodyForcesRefusal(v.get('region'), options['body']):
            raise Refused(refusal, 'rigid_body')
    return options


def build(v: dict, base, fields_check=None):
    """Check ``v`` in the dialog's order and return the configuration to store (raises Refused).
    ``fields_check(key, fields, needs_fields, region, refs)``: :func:`fields_refusal_of` when None."""
    from foamflow.base.monitor.monitor import FunctionObjectMonitorConfiguration, PWriteInterval
    from foamflow.openfoam.function_objects import generic_fo
    from foamflow.openfoam.function_objects.cadence import INTERVAL_FREE_CONTROLS
    name = str(v.get('name') or '').strip()
    name_refusal(name, base.name)
    key = v['function_object']
    needs_patches, needs_fields = needs(key, (v.get('cloud') or {}).get('selection', 'patch'))
    patches = list(v.get('patches') or [])
    if needs_patches and not patches:
        raise Refused('Select Patches.', 'patches', field_code='empty')
    fields = words(v.get('fields'))
    if refusal := (fields_check or fields_refusal_of)(key, fields, needs_fields, v.get('region'), v.get('expression_refs')):
        raise Refused(refusal, 'fields')
    options = _options(key, v, patches, fields)
    own = own_cadence(key, (v.get('age') or {}).get('execute_control', 'timeStep'))
    try:
        base = copy.deepcopy(base)
        base.name = name
        control = 'timeStep' if own else (v.get('write_control') or 'timeStep')
        cadence_rows = v.get('cadence')
        if control == 'timeStep':
            base.writeInterval = str(PWriteInterval(v['write_interval'], 'Write Interval', low=0, lowInclusive=False))
            # R2-fix6 AUD-017: a typed function object (foGeneric) takes no interval argument, so a
            # step count other than the v13 default (1) travels as the timeStep cadence.
            if generic_fo.isGenericKey(key) and int(base.writeInterval) != 1:
                options = {**options, 'cadence': {'control': 'timeStep', 'interval': int(base.writeInterval)}}
            window = ({k: x for k, x in opt.read_advanced('generic', control, cadence_rows).items()
                       if k in ('startTime', 'endTime')} if not own else {})  # GAP-V06-22/23: timeControl.C:86-89
            if window:
                options = {**options, 'cadence': {'control': 'timeStep', 'interval': int(base.writeInterval), **window}}
        else:  # the interval of a time-valued control is a time; the stored step count stays a whole number
            cadence = {'control': control, **opt.read_advanced('generic', control, cadence_rows)}
            if control not in INTERVAL_FREE_CONTROLS:
                interval = float(opt.parse_write_interval(v['write_interval'], 'Write Interval', control))
                cadence['interval'] = interval
                base.writeInterval = str(int(interval)) if interval >= 1 and interval == int(interval) else '1'
            options = {**options, 'cadence': cadence}
        return FunctionObjectMonitorConfiguration(monitorBase=base, functionObjectKey=key, region=v.get('region'),
                                                  patches=patches, fields=fields,
                                                  expressionRefs=list(v.get('expression_refs') or []),
                                                  options=options)
    except ValueError as e:
        raise Refused(str(e)) from e


def save(v: dict, base, is_new: bool, fields_check=None):
    """Check and store; returns the stored configuration (raises Refused)."""
    from foamflow.base.monitor.monitor import MonitorManager
    v = _field_writer_values(v); data = _field_writer_cadence(build(v, base, fields_check), v)  # noqa: E702 FF-1117l, one line
    try:
        if is_new:
            MonitorManager.addFunctionObjectMonitor(data)
        else:
            MonitorManager.updateFunctionObjectMonitor(data)
    except ValueError as e:
        raise Refused(str(e)) from e
    return data


# --------------------------------------------------------------------------- DF-24 / DF-25 (GW.6 gap, owner yes 2026-12-07)
# OpenFOAM 13 age reads nCorr with default 5 and diffusion with default false (src/functionObjects/solvers/age/
# age.C:118-124). Appended so that no line the register cites moves; the body above stays for the citation.
_age_values_before_df24 = age_values


def age_values(options: dict) -> dict:  # noqa: F811 -- DF-24 / DF-25 end-of-file override
    options = options or {}
    return {'execute_control': options.get('executeControl', 'timeStep'), 'n_corr': int(options.get('nCorr', 5)),
            'diffusion': bool(options.get('diffusion', False))}


age_values.__wrapped__ = _age_values_before_df24


# --------------------------------------------------------------------------- fx11 (guard C3, DF-23 extension)
# A custom forceCoeffs monitor without a pitchAxis (or with a zero one) is refused at OK with the text the case writer
# gives at Generate (custom.customPitchAxisRefusal -> force_coeffs.rawPitchAxisRefusal; forceCoeffs.C:167-168). build
# looks _options up at call time, so the dialog's OK and monitors.function_object.create / .edit both get it here.
# Appended so that no line the register cites moves.
_options_before_fx11 = _options


def _options(key: str, v: dict, patches, fields) -> dict:  # noqa: F811 -- fx11 end-of-file override
    options = _options_before_fx11(key, v, patches, fields)
    if key == CUSTOM_KEY:
        from foamflow.openfoam.function_objects.custom import customPitchAxisRefusal
        if refusal := customPitchAxisRefusal(options, str(v.get('name') or '').strip() or None):
            raise Refused(refusal, 'custom')
    return options


_options.__wrapped__ = _options_before_fx11


# GW.7 n2: the v13 templates by group (custom_starters.GROUPS); at the file tail so the cited lines stay put.
def _group_of(name: str) -> str:
    from foamflow.openfoam.function_objects.custom_starters import groupOf
    return groupOf(name)


def starter_groups() -> list:
    """The template groups with at least one template this case can run."""
    from foamflow.openfoam.function_objects.custom_starters import GROUPS
    return [title for title in GROUPS if starters(title)]


def starter_row(name: str) -> dict:
    """One starter as `monitors.choices` lists it."""
    foType, entries = starter(name)
    return {'name': name, 'type': foType, 'entries': entries, 'group': _group_of(name)}


# --------------------------------------------------------------------------- FF-1117l (R11.15, owner yes 2026-12-16)
# A function object that writes volume fields defaults to Write Control writeTime (v13
# etc/caseDicts/functions/fields/*: writeControl writeTime); its field is still computed every step, so monitors
# sample each step. An explicit timeStep choice is stored as the cadence, so the writer keeps it. Residuals, Courant
# and turbulenceFields keep timeStep (owner); text-output function objects are unchanged.
FIELD_WRITING_REGISTRY_KEYS = frozenset(('MachNo', 'Q', 'vorticity', 'wallShearStress', 'yPlus', 'wallHeatFlux',
                                         'heatTransferCoeff', 'pressure_total', 'exprField_celsius', 'streamLine'))


def writes_fields(key: str) -> bool:
    from foamflow.openfoam.function_objects import generic_fo
    return key in FIELD_WRITING_REGISTRY_KEYS or key in generic_fo.FIELD_WRITING_TYPED_KEYS


def default_write_control(key: str) -> str:
    return 'writeTime' if writes_fields(key) else 'timeStep'


_valuesOfBefore1117l = values_of


def _field_writer_values(v: dict) -> dict:
    """An API call that names no write control for a field writer gets writeTime (save builds from this)."""
    v = dict(v)
    if not v.get('write_control') and writes_fields(v.get('function_object')) \
            and str(v.get('write_interval') or '1').strip() in ('1', '1.0'):
        v['write_control'], v['write_interval'] = 'writeTime', '1'
    return v


def _field_writer_cadence(data, v: dict):
    """The default writeTime/1 stores no cadence (execute stays every step); an explicit timeStep is kept."""
    key = v.get('function_object')
    if not writes_fields(key):
        return data
    if data.options.get('cadence') == {'control': 'writeTime', 'interval': 1.0}:
        data.options = {k: x for k, x in data.options.items() if k != 'cadence'}
    elif not data.options.get('cadence') and (v.get('write_control') or 'timeStep') == 'timeStep' \
            and not own_cadence(key, (v.get('age') or {}).get('execute_control', 'timeStep')):
        data.options = {**data.options, 'cadence': {'control': 'timeStep', 'interval': int(data.monitorBase.writeInterval)}}
    return data


def _values_of_1117l(data) -> dict:
    out = _valuesOfBefore1117l(data)
    if writes_fields(data.functionObjectKey) and not (data.options or {}).get('cadence'):
        out['write_control'], out['write_interval'] = 'writeTime', '1'   # what the writer writes without a cadence
    return out


values_of = _values_of_1117l   # FF-1117l: what the dialog shows for a field writer without a cadence
