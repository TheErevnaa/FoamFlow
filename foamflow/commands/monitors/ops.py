# -*- coding: utf-8 -*-
"""Operations of the Monitors page, its dedicated dialogs, the Function Object
monitor dialog and the Function Objects page (work package S4-5). The rules
are ``rules.py`` (page, rows, the four dedicated dialogs), ``fo_rules.py``
(the Function Object dialog) and ``options.py`` (the shared option groups);
the views call the same functions.

* ``monitors.list`` / ``monitors.get``: the page's rows; what a dialog shows
  for a stored monitor, or opens a new one with.
* ``monitors.<kind>.create`` / ``.edit`` (kind: force, point, surface, volume,
  function_object): the dialog and OK. Values left out keep what the dialog
  opened with (create) or what is stored (edit). Checked in the dialog's order
  with its texts (``validation_failed``; a taken name is ``conflict``; a field
  the monitor's region cannot hold is ``not_applicable``; a point in no
  region is ``precondition_failed``/``no_region``).
* ``monitors.remove``, ``monitors.set_enabled``: the page's Delete and the
  row's Enabled box.
* ``monitors.add_menu``, ``monitors.choices``: what the Add menu and the
  dialogs' combos offer.
* ``monitors.function_objects.catalogue``: the Function Objects page.
"""
from __future__ import annotations

import copy

from ..errors import Conflict, FieldError, NotFound, PersistenceFailed, PreconditionFailed, \
    ValidationFailed
from ..operations import Operation, Param
from . import fo_rules, options as opt, rules

FAMILY = 'monitors'
SRC = 'view.solution.monitors.'
_DIALOG = {'force': 'force_dialog.ForceDialog', 'point': 'point_dialog.PointDialog',
           'surface': 'surface_dialog.SurfaceDialog', 'volume': 'volume_dialog.VolumeDialog',
           'function_object': 'function_object_dialog.FunctionObjectDialog'}

_TEXT = {'type': 'string'}
_VEC = {'type': 'array', 'items': _TEXT, 'minItems': 3, 'maxItems': 3}
_ROW = {'type': 'object', 'additionalProperties': False, 'properties': {
    'kind': {'type': 'string', 'enum': list(rules.KINDS)}, 'id': _TEXT, 'name': _TEXT, 'label': _TEXT,
    'text': _TEXT, 'enabled': {'type': 'boolean'}}}
_MONITOR = {'type': 'object', 'additionalProperties': False, 'properties': {
    'kind': {'type': 'string', 'enum': list(rules.KINDS)}, 'id': _TEXT,
    'values': {'type': 'object', 'description': "the dialog's settings in the command's shape (texts as typed)"},
    'row': {'type': ['object', 'null']}}}

# the command's parameters of each kind (beyond name / write_interval / write_control)
_COMMON = ('name', 'write_interval', 'write_control')
_OWN = {
    'force': ('advanced', 'coefficients', 'specification_method', 'drag_direction', 'lift_direction', 'pitch_axis',
              'angle_of_attack', 'angle_of_sideslip', 'center_of_rotation', 'region', 'boundaries'),
    'point': ('advanced', 'fixed_locations', 'interpolation_scheme', 'field', 'field_component', 'coordinate',
              'snap_onto_boundary'),
    'surface': ('advanced', 'report_type', 'field', 'field_component', 'surface'),
    'volume': ('advanced', 'report_type', 'field', 'field_component', 'volume'),
    'function_object': ('cadence', 'region', 'patches', 'fields', 'expression_refs', 'custom', 'average',
                        'min_max_mode', 'streamline', 'rigid_body', 'age', 'cloud', 'generic'),
}
_GROUPS = ('advanced', 'cadence', 'custom', 'average', 'streamline', 'age', 'cloud', 'generic')
_VECTORS = ('drag_direction', 'lift_direction', 'pitch_axis', 'center_of_rotation', 'coordinate')


# --------------------------------------------------------------------------- helpers
def _refuse(field, message, code='wrong_type'):  # field vocabulary: API_CONVENTIONS.md 4.2
    raise ValidationFailed(message, errors=[FieldError(field, code, message)])


def _raise(e: rules.Refused):
    """The dialog's refusal as the command's error."""
    if e.code == 'conflict':
        raise Conflict(str(e), field=e.field, reason='duplicate_name')
    if e.code == 'not_applicable':
        _refuse(e.field or 'values', str(e), 'not_applicable')  # a hidden / not-offered value: per field
    if e.code == 'precondition_failed':
        raise PreconditionFailed(str(e), reason='no_region')
    _refuse(e.field or 'values', str(e), e.field_code)


def _values_of(kind, data) -> dict:
    return fo_rules.values_of(data) if kind == 'function_object' else rules.values_of(kind, data)


def _stored(uuid):
    kind = rules.kind_of(uuid)
    if kind is None:
        raise NotFound(f'no monitor {uuid!r}', field='id')
    return kind, rules.stored(kind, uuid)


def _merge(kind: str, state: dict, given: dict) -> dict:
    """``given`` (the parameters that are not None) over ``state``; a group merges key by key."""
    out = copy.deepcopy(state)
    for key, value in given.items():
        if value is None:
            continue
        if key in _GROUPS:
            if not isinstance(value, dict):
                _refuse(key, f'{key} is an object')
            current = out.get(key) or {}
            unknown = sorted(set(value) - set(current)) if key not in ('generic',) else \
                sorted(set(value) - {'variant', 'item_name', 'params'})
            if unknown:
                _refuse(key, f'{key} has no {", ".join(unknown)} (it has {", ".join(sorted(current))})', 'unknown_field')
            if key == 'generic' and 'params' in value:
                value = {**value, 'params': {**(current.get('params') or {}), **(value['params'] or {})}}
            out[key] = {**current, **value}
        elif key in _VECTORS:
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                _refuse(key, f'{key} is three texts')
            out[key] = [str(x) for x in value]
        else:
            out[key] = value
    if kind != 'function_object' and out.get('write_control') not in opt.WRITE_CONTROL_VALUES:
        _refuse('write_control', f'write_control is one of {list(opt.WRITE_CONTROL_VALUES)}', 'not_a_choice')
    return out


def _point_region(values: dict, region, stored_region=None):
    """The region of a typed point: given, the stored one, or the only region of the case
    (the dialog locates it on the mesh; with several regions the command needs it)."""
    if (values.get('snap_onto_boundary') or '0') != '0':
        return None
    if region is not None:
        return region
    if stored_region is not None:
        return stored_region
    from foamflow.coredb import coredb
    return rules.point_region_without_mesh(coredb.CoreDB().getRegions())


def _take_id(data, id) -> None:  # noqa: A002 - the new monitor's id
    """A new monitor takes the id the caller gives (the dialog's own; its page lists the monitor by it)."""
    from uuid import UUID
    try:
        UUID(str(id))
    except ValueError:
        _refuse('id', 'id is a UUID text', 'wrong_type')
    if rules.kind_of(str(id)) is not None:
        raise Conflict(f'a monitor {id!r} exists', field='id', reason='duplicate_id')
    from foamflow_core.natural_name_uuid import uuidToNnstr
    base = data.monitorBase
    default_word = base.functionName == uuidToNnstr(base.uuid)
    base.uuid = type(base.uuid)(str(id)) if not isinstance(base.uuid, str) else str(id)
    if default_word:  # the function name new() derives from the id follows it (GG-805 names it on add)
        base.functionName = uuidToNnstr(base.uuid)


def _boundary_region(kind, values, given, region) -> None:
    """Force: boundaries given without a region are in their first boundary's region (as the selector
    sets it in the dialog)."""
    if kind == 'force' and given.get('boundaries') is not None and region is None:
        values['region'] = None


def _save(kind: str, values: dict, base, is_new: bool, region=None):
    try:
        if kind == 'function_object':
            data = fo_rules.save(values, base, is_new)
        else:
            if kind == 'point' and (values.get('snap_onto_boundary') or '0') == '0' and region is None:
                rules.head(kind, values, base.name)
                raise rules.Refused(rules.NO_REGION, 'coordinate', 'precondition_failed')
            data = rules.save(kind, values, base, is_new, region)
    except rules.Refused as e:
        _raise(e)
    return {'kind': kind, 'id': str(data.monitorBase.uuid), 'values': _values_of(kind, data),
            'row': rules.row(kind, rules.stored(kind, data.monitorBase.uuid))}


def _not_offered(function_object, offered, region=None) -> str:
    """Why a function object the Add menu does not offer here is refused, and what makes it accepted.

    Owner rule 2026-11-19: a conditional refusal states its reason. The region's own refusal comes first
    (what the dialog checked before routing), then why the case does not offer it (module_offer).
    """
    from foamflow.openfoam.function_objects import module_offer
    from foamflow.openfoam.function_objects.registry import region_refusal
    if region:
        try:
            why = region_refusal(function_object, region)
        except Exception:  # noqa: BLE001 -- an unknown key has no region rule
            why = ''
        if why:
            return why
    why = module_offer.whyNotOffered(function_object)
    if not why and function_object == fo_rules.RIGID_BODY_FORCES_KEY:
        why = 'it is offered while the mesh motion is Rigid Body Dynamics; set that motion in Dynamic Mesh.'
    if why:
        return f'{function_object!r} is refused: {why}'
    return f'{function_object!r} is not offered here (offered: {", ".join(offered)})'


# --------------------------------------------------------------------------- operations
def monitors_list() -> list:
    return [rules.row(kind, data) for kind, data in rules.monitors()]


def monitors_get(id=None, kind=None, function_object=None) -> dict:  # noqa: A002 - the monitor's id
    if id is not None:
        kind, data = _stored(id)
        return {'kind': kind, 'id': str(id), 'values': _values_of(kind, data), 'row': rules.row(kind, data)}
    if kind not in rules.KINDS:
        _refuse('kind', f'kind is one of {list(rules.KINDS)} (or give id)', 'not_a_choice')
    if kind == 'function_object':
        offered = [k for _t, k in fo_rules.functions()]  # what the Add menu and a new dialog offer here
        if function_object is not None and function_object not in offered:
            _refuse('function_object', _not_offered(function_object, offered), 'not_applicable')
        data = fo_rules.new(function_object)
    else:
        data = rules.new(kind)
    return {'kind': kind, 'id': str(data.monitorBase.uuid), 'values': _values_of(kind, data), 'row': None}


def _create(kind):
    def create(region=None, function_object=None, id=None, **given):  # noqa: A002 - the new monitor's id
        if kind == 'function_object':
            offered = [k for _t, k in fo_rules.functions()]  # what the Add menu and a new dialog offer here
            if function_object is not None and function_object not in offered:
                _refuse('function_object', _not_offered(function_object, offered, region), 'not_applicable')
            data = fo_rules.new(function_object)
            given['region'] = region
        else:
            data = rules.new(kind)
            if kind == 'force':
                given['region'] = region
        if id is not None:
            _take_id(data, id)
        values = _merge(kind, _values_of(kind, data), given)
        _boundary_region(kind, values, given, region)
        return _save(kind, values, data.monitorBase, True,
                     _point_region(values, region) if kind == 'point' else None)
    create.__name__ = f'{kind}_create'
    return create


def _edit(kind):
    def edit(id, region=None, **given):  # noqa: A002 - the monitor's id
        found, data = _stored(id)
        if found != kind:
            raise NotFound(f'monitor {id!r} is a {found} monitor, not a {kind} monitor', field='id')
        if kind in ('force', 'function_object'):
            given['region'] = region
        stored_region = data.region if kind == 'point' and given.get('coordinate') is None else None
        values = _merge(kind, _values_of(kind, data), given)
        _boundary_region(kind, values, given, region)
        return _save(kind, values, data.monitorBase, False,
                     _point_region(values, region, stored_region) if kind == 'point' else None)
    edit.__name__ = f'{kind}_edit'
    return edit


def monitors_remove(id) -> dict:  # noqa: A002 - the monitor's id
    kind, data = _stored(id)
    rules.remove(kind, id)
    return {'kind': kind, 'id': str(id), 'name': data.monitorBase.name}


def monitors_set_enabled(id, enabled: bool) -> dict:  # noqa: A002 - the monitor's id
    kind, _data = _stored(id)
    refusal, stored = rules.set_enabled(id, bool(enabled))
    if refusal:
        raise PersistenceFailed(refusal, field='enabled')
    return {'kind': kind, 'id': str(id), 'enabled': stored}


def monitors_add_menu() -> list:
    return rules.add_menu()


def monitors_choices(kind: str, region=None) -> dict:
    """What the combos of the dialog of ``kind`` offer."""
    if kind not in rules.KINDS:
        _refuse('kind', f'kind is one of {list(rules.KINDS)}', 'not_a_choice')
    out = {'write_controls': [{'value': v, 'text': t} for v, t in opt.WRITE_CONTROLS]}
    if kind == 'force':
        out['specification_methods'] = rules.specification_methods()
    elif kind in ('point', 'surface', 'volume'):
        out['fields'] = [{'text': t, 'id': f} for t, f in rules.field_choices(kind)]
        out['components'] = list(rules.COMPONENTS)
        if kind == 'point':
            out['interpolation_schemes'] = list(opt.FIXED_LOCATION_SCHEMES)
        else:
            out['report_types'] = [{'value': v, 'text': t} for v, t in rules.report_types(kind)]
    else:
        out.update(
            functions=[{'text': t, 'key': k} for t, k in fo_rules.functions()],
            regions=[{'text': t, 'region': r} for t, r in fo_rules.regions()],
            fields=[{'text': t, 'name': n} for t, n in fo_rules.available_fields()],
            expressions=[{'name': n, 'id': i} for n, i in fo_rules.expressions()],
            custom_types=fo_rules.custom_types(),
            starters=[fo_rules.starter_row(n)
                      for n in fo_rules.starters()],
            min_max_modes=[v for v, _t in fo_rules.MIN_MAX_MODES],
            age_execute=[v for v, _t in fo_rules.AGE_EXECUTE],
            clouds=fo_rules.cloud_names(),
            cloud_selections=[v for v, _t in fo_rules.CLOUD_SELECTIONS],
            average_bases=[v for v, _t in opt.AVERAGE_BASES],
            seed_types=[v for v, _t in opt.SEED_TYPES], track_modes=[v for v, _t in opt.TRACK_MODES],
            rigid_bodies=sorted(fo_rules.rigid_bodies(region)))
    return out


def catalogue(workflow: str = rules.ALL, category: str = rules.ALL) -> dict:
    filters = rules.catalogue_filters()
    if workflow not in filters['workflows']:
        _refuse('workflow', f'workflow is one of {filters["workflows"]}', 'not_a_choice')
    if category not in filters['categories']:
        _refuse('category', f'category is one of {filters["categories"]}', 'not_a_choice')
    return {'filters': filters, 'columns': list(rules.CATALOGUE_COLUMNS), 'rows': rules.catalogue(workflow, category)}


# --------------------------------------------------------------------------- the operation list
def _value_params(kind: str, create: bool) -> tuple:
    texts = {'name', 'write_interval', 'write_control', 'specification_method', 'angle_of_attack',
             'angle_of_sideslip', 'interpolation_scheme', 'field', 'field_component', 'snap_onto_boundary',
             'report_type', 'surface', 'volume', 'fields', 'min_max_mode', 'rigid_body'}
    out = []
    for name in _COMMON + _OWN[kind]:
        if name == 'region':
            continue
        if name in texts:
            t = 'string'
        elif name in ('coefficients', 'fixed_locations'):
            t = 'boolean'
        elif name in _VECTORS or name in ('boundaries', 'patches', 'expression_refs'):
            t = 'array'
        else:
            t = 'object'
        out.append(Param(name, t, required=False, default=None, nullable=True,
                         schema=_VEC if name in _VECTORS else None,
                         description='left out: ' + ('what the dialog opens with' if create else 'what is stored')))
    return tuple(out)


def operations() -> list:
    write_errors = ('validation_failed', 'conflict', 'precondition_failed', 'not_found', 'busy', 'no_case',
                    'persistence_failed')
    region = Param('region', 'string', required=False, default=None, nullable=True,
                   description="force: the boundaries' region; point: the typed point's region (the dialog "
                   'locates it on the mesh; left out: the only region of the case); function_object: the region')
    ops = [
        Operation('monitors.list', FAMILY, monitors_list, (), result='array',
                  result_schema={'type': 'array', 'items': _ROW}, errors=('no_case',),
                  description="the Monitors page's rows in its order", source=SRC + 'monitors_page.MonitorsPage._load'),
        Operation('monitors.get', FAMILY, monitors_get, (
            Param('id', 'string', required=False, default=None, nullable=True, description='a stored monitor'),
            Param('kind', 'string', required=False, default=None, nullable=True, choices=rules.KINDS,
                  description='without id: what a new monitor of this kind opens with'),
            Param('function_object', 'string', required=False, default=None, nullable=True,
                  description='function_object kind: the key a new one opens on')),
                  result='object', result_schema=_MONITOR, errors=('not_found', 'validation_failed',
                                                                  'no_case'),
                  description='what the dialog shows for a stored monitor, or opens a new one with',
                  source=SRC + 'monitors_page.MonitorsPage._edit'),
        Operation('monitors.remove', FAMILY, monitors_remove, (Param('id', 'string', description='the monitor'),),
                  result='object', errors=_REMOVE_ERRORS, writes=True, destructive=True,
                  plan_op='monitors.list', transaction='layer', refused_while_solver_runs=True,
                  description="the page's Delete (after its confirmation)", source=SRC + 'monitors_page.MonitorsPage._delete'),
        Operation('monitors.set_enabled', FAMILY, monitors_set_enabled, (
            Param('id', 'string', description='the monitor'), Param('enabled', 'boolean')),
                  result='object', errors=_ENABLED_ERRORS, writes=True,
                  transaction='layer', description="the row's Enabled box (MON-11)",
                  source=SRC + 'monitor_widget.MonitorWidget'),
        Operation('monitors.add_menu', FAMILY, monitors_add_menu, (), result='array', errors=('no_case',),
                  description="the page's Add menu: groups, entries, which open a dialog, which v13 offers here",
                  source=SRC + 'monitors_page.MonitorsPage._buildAddMenu'),
        Operation('monitors.choices', FAMILY, monitors_choices, (
            Param('kind', 'string', choices=rules.KINDS),
            Param('region', 'string', required=False, default=None, nullable=True,
                  description='function_object: the region whose rigid bodies are listed')),
                  result='object', errors=('validation_failed', 'no_case'),
                  description="what the dialog's combos and pickers offer (fields, report types, functions, "
                  'starters, clouds, ...)', source=SRC + 'function_object_dialog.FunctionObjectDialog.__init__'),
        Operation('monitors.function_objects.catalogue', FAMILY, catalogue, (
            Param('workflow', 'string', required=False, default=rules.ALL),
            Param('category', 'string', required=False, default=rules.ALL)),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description='the read-only function object library of the Function Objects page, filtered',
                  source='view.solution.function_objects.function_objects_page.FunctionObjectsPage._refilter'),
    ]
    for kind in rules.KINDS:
        extra = (region,) if kind in ('force', 'point', 'function_object') else ()
        if kind == 'function_object':
            extra += (Param('function_object', 'string', required=False, default=None, nullable=True,
                            description='the key (left out: the first one offered)'),)
        new_id = Param('id', 'string', required=False, default=None, nullable=True,
                       description="the new monitor's id (a UUID text; the dialog gives its own; left out: a fresh one)")
        ops.append(Operation(f'monitors.{kind}.create', FAMILY, _create(kind),
                             extra + (new_id,) + _value_params(kind, True),
                             result='object', result_schema=_MONITOR, errors=write_errors, writes=True,
                             transaction='layer', refused_while_solver_runs=True,
                             description=f"the {kind.replace('_', ' ')} dialog for a new monitor and OK",
                             source=SRC + _DIALOG[kind] + '._accept'))
        ops.append(Operation(f'monitors.{kind}.edit', FAMILY, _edit(kind),
                             (Param('id', 'string', description='the monitor'),) + extra[:1]
                             + _value_params(kind, False),
                             result='object', result_schema=_MONITOR, errors=write_errors, writes=True,
                             transaction='layer', refused_while_solver_runs=True,
                             description=f"the {kind.replace('_', ' ')} dialog for a stored monitor and OK "
                             '(the function object key does not change)',
                             source=SRC + _DIALOG[kind] + '._accept'))
    return ops


__all__ = ['operations', 'monitors_list', 'monitors_get', 'monitors_remove', 'monitors_set_enabled',
           'monitors_add_menu', 'monitors_choices', 'catalogue']

# declared errors (API_CONVENTIONS.md 10): the session's codes that follow from the flags included
_REMOVE_ERRORS = ('not_found', 'no_case', 'confirm_required', 'busy', 'validation_failed')
_ENABLED_ERRORS = ('not_found', 'persistence_failed', 'no_case', 'validation_failed')
