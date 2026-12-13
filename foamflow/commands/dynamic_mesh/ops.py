# -*- coding: utf-8 -*-
"""Operations of the family ``dynamic_mesh`` (the dynamic-mesh page and its
dialogs, stream S5).

Every write edits the shared dynamic-mesh model and stores it at
``/dynamicMesh`` in the same command (``model.editing``); the shared model is
put back on any refusal. The page edits a draft of the same model with the
same rules (``rules.py``) and commits it on its Save.
"""
from __future__ import annotations

import copy

from ..errors import ConfirmRequired, FieldError, NotApplicable, NotFound, ValidationFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'dynamic_mesh'

_REGION = Param('region', 'string', required=False, default='',
                description="mesh region; '' on a single-region case (on a multi-region case '' is the "
                "first region, where the page's region selector starts)")


def _model():
    from . import model
    return model


def _get() -> dict:
    """The stored dynamic-mesh element of the shared model, as XML text."""
    from lxml import etree
    return {'xml': etree.tostring(_model().shared().toElement('dynamicMesh'), encoding='unicode'),
            'regions': _model().regions()}


def region_name(region: str) -> str:
    """The region the page would edit; NotFound for a name the case does not have."""
    regions = _model().regions()
    if len(regions) > 1:
        if not region:
            return regions[0]
        if region not in regions:
            raise NotFound(f'no mesh region {region!r}', reason='unknown_region', regions=regions)
        return region
    if region and region not in regions:
        raise NotFound(f'no mesh region {region!r}', reason='unknown_region', regions=regions)
    return ''


def refused(e: rules.DynamicMeshInputError) -> ValidationFailed:
    from .shape_rules import command_error      # one error vocabulary (shape items 2026-11-18)
    return command_error(e)


def read(region: str):
    """A copy of what the page shows for ``region`` (reads never add a regionMotion)."""
    name = region_name(region)
    return rules.region_motion(copy.deepcopy(_model().shared()), name), name


def edit(region: str, fn):
    """Run ``fn(region motion, root)`` on the shared model and store it; a refused value
    puts everything back and is ``validation_failed`` with the page's sentence."""
    name = region_name(region)
    try:
        with _model().editing() as root:
            return fn(rules.region_motion(root, name), root), name
    except rules.DynamicMeshInputError as e:
        raise refused(e) from None


def obj_schema(keys, flags=(), enums=None, required=(), numbers=()) -> dict:
    from .shape_rules import NUMBER_SCHEMA
    enums = enums or {}
    props = {}
    for k in keys:
        if k in flags:
            props[k] = {'type': 'boolean'}
        elif k in numbers:
            props[k] = dict(NUMBER_SCHEMA)
        elif k in enums:
            props[k] = {'type': 'string', 'enum': list(enums[k])}
        else:
            props[k] = {'type': 'string'}
    return {'type': 'object', 'properties': props, 'additionalProperties': False,
            **({'required': list(required)} if required else {})}


def values_result(values_schema) -> dict:
    return {'type': 'object', 'required': ['region', 'values'], 'properties': {
        'region': {'type': 'string'}, 'values': values_schema, 'applies': {'type': 'boolean'},
        'choices': {'type': 'object'}}}


# ---------------------------------------------------------------------------
# Part 1: motion type, motion solver, inkJet / interpolator

_MODE = Param('mode', 'string', choices=rules.MODES,
              description='the Change Motion Type choice: none, moving_cell_zone, moving_boundary, '
              'rigid_body_dynamics, multi_valve_engine (engine / reciprocating), ink_jet, interpolator')
_TYPE_STATE = {'type': 'object', 'required': ['region', 'mode', 'motion_type', 'mover_type'], 'properties': {
    'region': {'type': 'string'}, 'mode': {'type': 'string', 'enum': list(rules.MODES)},
    'motion_type': {'type': 'string'}, 'mover_type': {'type': 'string'},
    'motion_solver_flavor': {'type': 'string'}, 'changed': {'type': 'boolean'},
    'modes': {'type': 'array', 'items': {'type': 'string'}}}}
_PLAN = {'type': 'object', 'required': ['changes', 'question'], 'properties': {
    'changes': {'type': 'boolean'}, 'question': {'type': 'string'}, 'from': {'type': 'string'},
    'to': {'type': 'string'}}}


def motion_type_get(region: str = '') -> dict:
    motion, name = read(region)
    return {'region': name, **rules.motion_type_state(motion), 'modes': list(rules.MODES)}


def motion_type_plan(mode: str, region: str = '') -> dict:
    motion, _ = read(region)
    changes = rules.motion_type_changes(motion, {'mode': mode})
    return {'changes': changes, 'question': rules.MOTION_TYPE_QUESTION if changes else '',
            'from': rules.mode_of(motion), 'to': mode}


def motion_type_set(mode: str, region: str = '', confirm: bool = False) -> dict:
    motion, name = read(region)
    if not rules.motion_type_changes(motion, {'mode': mode}):
        return {'region': name, **rules.motion_type_state(motion), 'changed': False}
    if not confirm:
        raise ConfirmRequired(rules.MOTION_TYPE_QUESTION, operation='dynamic_mesh.motion_type.set',
                              plan_op='dynamic_mesh.motion_type.plan')

    def fn(m, root):
        rules.set_motion_type(m, {'mode': mode})
        return rules.motion_type_state(m)
    state, name = edit(region, fn)
    return {'region': name, **state, 'changed': True}


def motion_solver_get(region: str = '') -> dict:
    motion, name = read(region)
    return {'region': name, 'values': rules.motion_solver_values(motion.advancedOptions),
            'choices': rules.motion_solver_choices()}


def motion_solver_set(values: dict, region: str = '') -> dict:
    def fn(motion, root):
        rules.apply_motion_solver(motion.advancedOptions, values)
        return rules.motion_solver_values(motion.advancedOptions)
    out, name = edit(region, fn)
    return {'region': name, 'values': out}


def simple_mover_get(region: str = '') -> dict:
    motion, name = read(region)
    return {'region': name, 'applies': rules.is_simple_mover(motion),
            'values': rules.simple_mover_values(motion.advancedOptions)}


def simple_mover_set(values: dict, region: str = '') -> dict:
    motion, name = read(region)
    if not rules.is_simple_mover(motion):
        raise NotApplicable('the inkJet / interpolator values apply only when the mover is inkJet or '
                            'interpolator (dynamic_mesh.motion_type.set)', reason='not_simple_mover')

    def fn(m, root):
        rules.apply_simple_mover(m.advancedOptions, values)
        return rules.simple_mover_values(m.advancedOptions)
    out, name = edit(region, fn)
    return {'region': name, 'applies': True, 'values': out}


def _part1() -> list:
    solver_schema = obj_schema(rules.MOTION_SOLVER_KEYS, flags=('rigid_body_report',),
                               enums=rules.motion_solver_choices(), numbers=rules.MOTION_SOLVER_NUMBER_KEYS)
    mover_schema = obj_schema(rules.SIMPLE_MOVER_KEYS, flags=('interpolator_displacement',),
                              numbers=rules.SIMPLE_MOVER_NUMBER_KEYS)
    write_errors = ('validation_failed', 'not_found', 'persistence_failed')
    return [
        Operation('dynamic_mesh.motion_type.get', FAMILY, motion_type_get, (_REGION,), result='object',
                  result_schema=_TYPE_STATE, errors=('not_found',),
                  description='the motion type of a region: the Change Motion Type choice (mode), the stored '
                  'motion type, mover type and motion-solver flavour'),
        Operation('dynamic_mesh.motion_type.plan', FAMILY, motion_type_plan, (_MODE, _REGION), result='object',
                  result_schema=_PLAN, errors=('not_found',),
                  description='plan of dynamic_mesh.motion_type.set: whether the choice changes the motion type '
                  "and the page's question (answered by confirm=true)"),
        Operation('dynamic_mesh.motion_type.set', FAMILY, motion_type_set,
                  (_MODE, _REGION, Param('confirm', 'boolean', required=False, default=False,
                                         description="answers the page's question; needed when the choice "
                                         'changes the motion type')),
                  result='object', result_schema=_TYPE_STATE, errors=write_errors + ('confirm_required',),
                  reads=True, writes=True, transaction='command', plan_op='dynamic_mesh.motion_type.plan',
                  description='Change Motion Type > OK: motion type, mover type, motion-solver flavour and the '
                  "region's enabled flag; bodies and motion definitions stay stored",
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._motionTypeChanged'),
        Operation('dynamic_mesh.motion_solver.get', FAMILY, motion_solver_get, (_REGION,), result='object',
                  result_schema=values_result(solver_schema), errors=('not_found',),
                  description='the OpenFOAM 13 Motion Solver group of a region as a plain dict, and its choices'),
        Operation('dynamic_mesh.motion_solver.set', FAMILY, motion_solver_set,
                  (Param('values', 'object', schema=solver_schema,
                         description='the Motion Solver group as a plain dict (keys of '
                         'dynamic_mesh.motion_solver.get; texts as typed; keys not given stay)'), _REGION),
                  result='object', result_schema=values_result(solver_schema), errors=write_errors,
                  reads=True, writes=True, transaction='command',
                  description="the Motion Solver group's values (motion solver, diffusivity, solver parameters, "
                  'component, frozen points zone, report, directional and six-DoF values); refused as a '
                  "whole with the page's sentence",
                  source='view.setup.dynamic_mesh.moving_boundary.solver_group.MovingBoundarySolverGroup.apply'),
        Operation('dynamic_mesh.simple_mover.get', FAMILY, simple_mover_get, (_REGION,), result='object',
                  result_schema=values_result(mover_schema), errors=('not_found',),
                  description='the inkJet / interpolator mover values of a region and whether they apply'),
        Operation('dynamic_mesh.simple_mover.set', FAMILY, simple_mover_set,
                  (Param('values', 'object', schema=mover_schema,
                         description='inkJet / interpolator values (keys of dynamic_mesh.simple_mover.get; '
                         'an empty text stores the default; keys not given stay)'), _REGION),
                  result='object', result_schema=values_result(mover_schema),
                  errors=write_errors + ('not_applicable',), reads=True, writes=True, transaction='command',
                  description='the inkJet amplitude / frequency / reference plane and the interpolator field / '
                  'scheme / displacement flag (only when the mover is inkJet or interpolator)',
                  source='view.setup.dynamic_mesh.simple_mover_page.SimpleMoverPage.apply'),
    ]


# ---------------------------------------------------------------------------
# Part 2: moving cell zone motion definitions and their motion functions

def _mr():
    from . import motion_rules
    return motion_rules


def _function_schema() -> dict:
    mr = _mr()
    vec = {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {'type': ['string', 'number']}}
    props = {'type': {'type': 'string', 'enum': list(mr.FUNCTION_KEYS)}, 'uuid': {'type': 'string'}}
    for keys in mr.FUNCTION_KEYS.values():
        for k in keys:
            if k in mr.VECTORS:
                props[k] = vec
            elif k in mr.FLAGS:
                props[k] = {'type': 'boolean'}
            elif k in mr.ROWS:
                props[k] = {'type': 'array', 'items': {'type': 'array', 'minItems': mr.ROWS[k],
                                                       'maxItems': mr.ROWS[k], 'items': {'type': 'number'}}}
            else:   # DMPHYS item 7: import_file is a path the local API checks (_IMPORT_FILE, module tail)
                props[k] = dict(_IMPORT_FILE) if k == 'import_file' else {'type': ['string', 'number']}
    return {'type': 'object', 'required': ['type'], 'properties': props, 'additionalProperties': False}


def _definition_schema() -> dict:
    return {'type': 'object', 'additionalProperties': False, 'properties': {
        'name': {'type': 'string'}, 'cell_zones': {'type': 'array', 'items': {'type': 'string'}},
        'functions': {'type': 'array', 'items': _function_schema()}}}


def _cell_zone_motion(motion):
    if rules.mode_of(motion) != 'moving_cell_zone':
        raise NotApplicable('motion definitions apply only when the motion type is moving_cell_zone '
                            '(dynamic_mesh.motion_type.set)', reason='not_moving_cell_zone')
    return motion


def _definition_index(motion, name: str) -> int:
    for i, md in enumerate(motion.motionDefinitions):
        if md.name == name:
            return i
    raise NotFound(f'no motion definition {name!r}', reason='unknown_definition',
                   names=[md.name for md in motion.motionDefinitions])


def motion_definition_list(region: str = '') -> dict:
    motion, name = read(region)
    return {'region': name, 'applies': rules.mode_of(motion) == 'moving_cell_zone',
            'definitions': [_mr().motion_definition_values(md) for md in motion.motionDefinitions],
            'cell_zones': _mr().selectable_cell_zones(), 'next_name': _mr().next_motion_name(motion)}


def motion_function_check(function: dict) -> dict:
    mr = _mr()
    try:
        values = dict(function)
        mf = mr.new_motion_function(values.pop('type', None), 1)
        values.pop('uuid', None)
        imported = mr.read_import(values.pop('import_file')) if 'import_file' in values else None
        mr.apply_motion_function(mf, values, imported, keep_import=False)
    except rules.DynamicMeshInputError as e:
        raise refused(e) from None
    out = mr.motion_function_values(mf)
    out.pop('uuid')
    return {'values': out}


def motion_definition_add(values: dict, region: str = '') -> dict:
    mr = _mr()

    def fn(motion, root):
        _cell_zone_motion(motion)
        mr.check_definition_keys(values)
        cell_zones = mr.check_cell_zones(values.get('cell_zones', []))
        functions = mr.build_functions(values.get('functions', []))
        md = mr.new_motion_definition(motion)
        existing = {m.name for m in motion.motionDefinitions}
        mr.apply_motion_definition(md, values.get('name', md.name), cell_zones, functions, existing)
        mr.add_motion_definition(motion, md)
        return mr.motion_definition_values(md)
    out, name = edit(region, fn)
    return {'region': name, 'definition': out}


def motion_definition_update(name: str, values: dict, region: str = '') -> dict:
    mr = _mr()

    def fn(motion, root):
        _cell_zone_motion(motion)
        md = motion.motionDefinitions[_definition_index(motion, name)]
        mr.check_definition_keys(values)
        cell_zones = mr.check_cell_zones(values['cell_zones']) if 'cell_zones' in values else list(md.cellZones)
        functions = (mr.build_functions(values['functions'], md.motionFunctions) if 'functions' in values
                     else [copy.deepcopy(mf) for mf in md.motionFunctions])
        existing = {m.name for m in motion.motionDefinitions if m is not md}
        mr.apply_motion_definition(md, values.get('name', md.name), cell_zones, functions, existing)
        return mr.motion_definition_values(md)
    out, region_ = edit(region, fn)
    return {'region': region_, 'definition': out}


def motion_definition_move(name: str, direction: str, region: str = '') -> dict:
    mr = _mr()

    def fn(motion, root):
        _cell_zone_motion(motion)
        row = _definition_index(motion, name)
        to = row - 1 if direction == 'up' else row + 1
        if not 0 <= to < len(motion.motionDefinitions):
            end = 'first' if direction == 'up' else 'last'
            raise rules.DynamicMeshInputError(f'{name!r} is already the {end} motion definition',
                                              field='direction', reason='at_end')
        mr.move_motion_definition(motion, row, to)
        return [md.name for md in motion.motionDefinitions]
    out, region_ = edit(region, fn)
    return {'region': region_, 'names': out}


def motion_definition_remove(name: str, region: str = '') -> dict:
    mr = _mr()

    def fn(motion, root):
        _cell_zone_motion(motion)
        mr.remove_motion_definition(motion, _definition_index(motion, name))
        return [md.name for md in motion.motionDefinitions]
    out, region_ = edit(region, fn)
    return {'region': region_, 'names': out}


def _part2() -> list:
    fschema = _function_schema()
    dschema = _definition_schema()
    defn = {'type': 'object', 'required': ['name', 'order', 'cell_zones', 'functions'], 'properties': {
        'name': {'type': 'string'}, 'order': {'type': 'integer'},
        'cell_zones': {'type': 'array', 'items': {'type': 'string'}},
        'functions': {'type': 'array', 'items': {'type': 'object'}}}}
    one = {'type': 'object', 'required': ['region', 'definition'], 'properties': {
        'region': {'type': 'string'}, 'definition': defn}}
    names = {'type': 'object', 'required': ['region', 'names'], 'properties': {
        'region': {'type': 'string'}, 'names': {'type': 'array', 'items': {'type': 'string'}}}}
    werr = ('validation_failed', 'not_found', 'not_applicable', 'persistence_failed')
    name_param = Param('name', 'string', description='the motion definition (its name in the Motion Definitions list)')
    return [
        Operation('dynamic_mesh.motion_definition.list', FAMILY, motion_definition_list, (_REGION,),
                  result='object', errors=('not_found',),
                  result_schema={'type': 'object', 'required': ['region', 'applies', 'definitions'], 'properties': {
                      'region': {'type': 'string'}, 'applies': {'type': 'boolean'},
                      'definitions': {'type': 'array', 'items': defn}, 'cell_zones': {'type': 'object'},
                      'next_name': {'type': 'string'}}},
                  description='the Motion Definitions list of a region (moving cell zone): each definition '
                  'with its cell zones and motion functions as plain dicts; the cell zones Select offers; the '
                  'name Add proposes'),
        Operation('dynamic_mesh.motion_function.check', FAMILY, motion_function_check,
                  (Param('function', 'object', schema=fschema,
                         description='a motion function as a plain dict: type and the fields of its dialog '
                         '(vectors as three texts; omega_rows / position_rows as the sheet dialog rows; '
                         'import_file: a six-DoF table file path)'),),
                  result='object', errors=('validation_failed',),
                  result_schema={'type': 'object', 'required': ['values'], 'properties': {
                      'values': {'type': 'object'}}},
                  description="the OK of a motion-function dialog without storing: the dialog's checks and "
                  'sentences, and the values as they would be kept',
                  source='view.setup.dynamic_mesh.motion_functions.motion_function_dialogs'),
        Operation('dynamic_mesh.motion_definition.add', FAMILY, motion_definition_add,
                  (Param('values', 'object', schema=dschema,
                         description='name (default: the name Add proposes), cell_zones (ids Select offers; '
                         'default none = entire domain), functions (motion function dicts, in order)'), _REGION),
                  result='object', result_schema=one, errors=werr, reads=True, writes=True,
                  transaction='command',
                  description='Motion Definitions > Add > OK: a definition with its motion functions; refused '
                  "as a whole with the first dialog sentence (a function's, then the definition's)",
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._addMotionDefinition'),
        Operation('dynamic_mesh.motion_definition.update', FAMILY, motion_definition_update,
                  (name_param, Param('values', 'object', schema=dschema,
                                     description='keys to change: name, cell_zones, functions (the whole list; '
                                     'a dict whose uuid names a function of this definition edits it, others '
                                     'are new)'), _REGION),
                  result='object', result_schema=one, errors=werr, reads=True, writes=True,
                  transaction='command',
                  description='Motion Definitions > Edit > OK',
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._editMotionDefinition'),
        Operation('dynamic_mesh.motion_definition.move', FAMILY, motion_definition_move,
                  (name_param, Param('direction', 'string', choices=('up', 'down'),
                                     description='Move Up or Move Down'), _REGION),
                  result='object', result_schema=names, errors=werr, reads=True, writes=True,
                  transaction='command',
                  description='Motion Definitions > Move Up / Move Down (the orders are renumbered)',
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._moveMd'),
        Operation('dynamic_mesh.motion_definition.remove', FAMILY, motion_definition_remove,
                  (name_param, _REGION),
                  result='object', result_schema=names, errors=werr, reads=True, writes=True,
                  transaction='command',
                  description='Motion Definitions > Remove (the other orders are kept as they are)',
                  source='view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage._removeMd'),
    ]


# ---------------------------------------------------------------------------
# Part 3: moving boundaries (Point Motion, Rigid Body Motion, displacement
# coefficients, square wave) and the Preset dialog

def _br():
    from . import boundary_rules
    return boundary_rules


def _boundary_motion(motion):
    if rules.mode_of(motion) != 'moving_boundary':
        raise NotApplicable('moving boundaries apply only when the motion type is moving_boundary '
                            '(dynamic_mesh.motion_type.set)', reason='not_moving_boundary')
    return motion


def _boundary_entry(motion, boundary: str):
    """The Moving Boundary list entry named ``boundary``; a constraint boundary is shown
    disabled (it cannot be selected, edited or given a preset)."""
    br = _br()
    names = []
    for entry in motion.movingBoundaries:
        name = br.boundary_name(entry.boundary)
        names.append(name)
        if name == boundary:
            if br.constrained(entry.boundary):     # per field (SH-002): the page shows it disabled
                raise rules.DynamicMeshInputError(f'{boundary!r} is a constraint boundary: the page shows it '
                                                  'disabled', field='boundary', reason='constrained_boundary')
            return entry
    raise NotFound(f'no moving boundary {boundary!r}', reason='unknown_boundary', names=names)


def moving_boundary_list(region: str = '') -> dict:
    motion, name = read(region)
    return {'region': name, 'applies': rules.mode_of(motion) == 'moving_boundary',
            'boundaries': [_br().boundary_values(e) for e in motion.movingBoundaries]}


def moving_boundary_update(boundary: str, values: dict, region: str = '') -> dict:
    def fn(motion, root):
        _boundary_motion(motion)
        entry = _boundary_entry(motion, boundary)
        _br().update_point_motion(entry, values)
        return _br().boundary_values(entry)
    out, name = edit(region, fn)
    return {'region': name, 'boundary': out}


def moving_boundary_preset(boundary: str, preset: str, values: dict = None, region: str = '') -> dict:
    from . import boundary_presets as bp

    def fn(motion, root):
        _boundary_motion(motion)
        entry = _boundary_entry(motion, boundary)
        from .shape_rules import check_preset_offered      # SH-019: the preset must fit the boundary
        check_preset_offered(entry, preset)
        bp.applyMovingBoundaryPreset(entry, bp.MovingBoundaryPreset(preset), bp.preset_values(values or {}))
        return _br().boundary_values(entry)
    out, name = edit(region, fn)
    return {'region': name, 'boundary': out}


def _part3() -> list:
    br = _br()
    from . import boundary_presets as bp
    vec = {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {'type': ['string', 'number']}}
    text = {'type': ['string', 'number']}

    def cells(n):
        return {'type': 'array', 'minItems': n, 'maxItems': n, 'items': text}
    ramp = {'type': ['object', 'null'], 'additionalProperties': False, 'properties': {
        'type': {'type': 'string', 'enum': list(br.RAMP_TYPES)}, 'constant': text,
        'table': {'type': 'array', 'items': cells(2)}}}
    rigid = {'type': 'object', 'additionalProperties': False, 'properties': {
        **{k: text for k in br.RIGID_BODY_TEXTS}, **{k: vec for k in br.RIGID_BODY_VECTORS},
        **{k: cells(n) for k, n in br.RIGID_BODY_TENSORS.items()},
        **{k: {'type': 'string', 'enum': list(c)} for k, c in br.RIGID_BODY_CHOICES.items()},
        'use_boundary_orientation': {'type': 'boolean'},
        'restraints': {'type': 'array', 'items': {'type': ['string', 'object']}}}}   # FF-0276: uuid or by value
    disp = {'type': 'object', 'additionalProperties': False, 'properties': {
        **{k: vec for k in br.DISPLACEMENT_VECTORS}, **{k: text for k in br.DISPLACEMENT_TEXTS},
        **{k: ramp for k in br.RAMPS},
        'project_mode': {'type': 'string', 'enum': ['nearest', 'pointNormal', 'fixedNormal']},
        'wedge_plane': {'type': 'integer', 'enum': [-1, 0, 1, 2]}}}
    point = {'type': 'object', 'additionalProperties': False, 'properties': {
        'point_motion_type': {'type': 'string', 'enum': list(br.TYPE_RADIOS)},
        'use_fixed_normal': {'type': 'boolean'}, 'normal': vec,
        'functions': {'type': 'array', 'items': _function_schema()}, 'rigid_body': rigid, 'displacement': disp}}
    preset_schema = {'type': 'object', 'additionalProperties': False, 'properties': {
        **{k: vec for k in bp.PRESET_VECTORS}, 'rpm': text, 'frequency': text, 'mass': text}}
    entry = {'type': 'object', 'required': ['boundary', 'constrained', 'point_motion_type'], 'properties': {
        'boundary': {'type': 'string'}, 'constrained': {'type': 'boolean'},
        'point_motion_type': {'type': 'string'}, 'use_fixed_normal': {'type': 'boolean'},
        'normal': {'type': 'array'}, 'functions': {'type': 'array', 'items': {'type': 'object'}},
        'rigid_body': {'type': 'object'}, 'displacement': {'type': 'object'},
        'offered_types': {'type': 'array', 'items': {'type': 'string'}},
        'offered_functions': {'type': 'array', 'items': {'type': 'string'}}}}
    one = {'type': 'object', 'required': ['region', 'boundary'], 'properties': {
        'region': {'type': 'string'}, 'boundary': entry, **_warnings_property()}}
    werr = ('validation_failed', 'not_found', 'not_applicable', 'persistence_failed')
    boundary_param = Param('boundary', 'string', description='the boundary (its name in the Moving Boundary list)')
    return [
        Operation('dynamic_mesh.moving_boundary.list', FAMILY, moving_boundary_list, (_REGION,),
                  result='object', errors=('not_found',),
                  result_schema={'type': 'object', 'required': ['region', 'applies', 'boundaries'], 'properties': {
                      'region': {'type': 'string'}, 'applies': {'type': 'boolean'},
                      'boundaries': {'type': 'array', 'items': entry}}},
                  description='the Moving Boundary list of a region: each boundary with its point motion as '
                  'plain dicts (motion functions, rigid body motion, displacement coefficients), whether the '
                  "page shows it disabled (constraint boundary), the types the type dialog enables and the "
                  'motion functions the Add menu offers'),
        Operation('dynamic_mesh.moving_boundary.update', FAMILY, moving_boundary_update,
                  (boundary_param, Param('values', 'object', schema=point,
                                         description='keys to change: point_motion_type, use_fixed_normal, normal, '
                                         'functions (the whole list; a dict whose uuid names a function of this '
                                         'boundary edits it, others are new), rigid_body (keys of the Rigid Body '
                                         'Motion dialog; restraints in the new order: a stored uuid, or {type, ...} new / {uuid, ...} edited), '
                                         'displacement (the coefficient page; read only for its types)'),
                   _REGION),
                  result='object', result_schema=one, errors=werr, reads=True, writes=True,
                  transaction='command',
                  description='Moving Boundary > Edit > OK (Point Motion dialog with its type dialog, motion '
                  'functions incl. the square-wave velocity, Rigid Body Motion dialog and displacement page); '
                  'refused as a whole with the first dialog sentence',
                  source='view.setup.dynamic_mesh.moving_boundary.point_motion_dialog.PointMotionDialog._accept'),
        Operation('dynamic_mesh.moving_boundary.preset', FAMILY, moving_boundary_preset,
                  (boundary_param,
                   Param('preset', 'string', choices=tuple(p.value for p in bp.MovingBoundaryPreset),
                         description='the Preset choice: fixed, slip, fixedNormalSlip, translation, rotation, '
                         'oscillation, rigidBody'),
                   Param('values', 'object', required=False, default=None, schema=preset_schema,
                         description="the Preset dialog's fields (velocity, origin, axis, normal, amplitude, rpm, "
                         'frequency, mass); keys not given keep the defaults; every field is checked'),
                   _REGION),
                  result='object', result_schema=one, errors=werr, reads=True, writes=True,
                  transaction='command',
                  description='Moving Boundary > Preset > OK: the preset replaces the motion functions and sets '
                  'the point motion type (and the normal or rigid-body mass / centre)',
                  source='view.setup.dynamic_mesh.moving_boundary.moving_boundary_preset_dialog.'
                  'MovingBoundaryPresetDialog._accept'),
    ]


def operations() -> list:
    return [
        Operation('dynamic_mesh.model.get', FAMILY, _get, (),
                  result='object', result_schema={'type': 'object', 'required': ['xml', 'regions'], 'properties': {
                      'xml': {'type': 'string'}, 'regions': {'type': 'array', 'items': {'type': 'string'}}}},
                  description='the shared dynamic-mesh model as the XML the store keeps, and the mesh regions',
                  source='services.dynamic_mesh.dynamic_mesh_service'),
    ] + _part1() + _part2() + _part3()


# DMPHYS item 7 (2026-11-19): the six-DoF table a motion function imports ('import_file' of
# _function_schema: dynamic_mesh.motion_function.check, motion_definition.add / update,
# moving_boundary.update) is a file the operation reads, so it is declared a path: the local
# API checks it against its allowed folders (local_api/allow_roots.check_operation) like a
# top-level path parameter.
_IMPORT_FILE = {'type': 'string', 'x-kind': 'path'}


# DMPHYS A1/A2 (owner rule 2026-11-19), at the tail so no cited line moves (FF-H712): the Rigid
# Body Motion dialog accepts values OpenFOAM 13 runs but whose physics breaks, with a warning;
# dynamic_mesh.moving_boundary.update returns them as ``warnings`` (solver_limits.collecting).
def _warnings_property() -> dict:
    from .solver_limits import WARNINGS_SCHEMA
    return {'warnings': WARNINGS_SCHEMA}


_moving_boundary_update_quiet = moving_boundary_update


def moving_boundary_update(boundary: str, values: dict, region: str = '') -> dict:     # noqa: F811
    from .solver_limits import collecting
    with collecting() as warnings:
        out = _moving_boundary_update_quiet(boundary, values, region)
    return {**out, 'warnings': warnings}


moving_boundary_update.__wrapped__ = _moving_boundary_update_quiet


# DMPHYS phase 3 (owner answers 2026-11-19), at the tail (FF-H712): a motion definition's
# functions accepted with a physics warning (a linearOscillation or squareWave frequency of 0 or
# below; motion_rules) are returned as ``warnings``, the notice the page's Save shows.
_motion_definition_add_quiet = motion_definition_add
_motion_definition_update_quiet = motion_definition_update


def motion_definition_add(values: dict, region: str = '') -> dict:     # noqa: F811
    from .solver_limits import collecting
    with collecting() as warnings:
        out = _motion_definition_add_quiet(values, region)
    return {**out, 'warnings': warnings}


def motion_definition_update(name: str, values: dict, region: str = '') -> dict:     # noqa: F811
    from .solver_limits import collecting
    with collecting() as warnings:
        out = _motion_definition_update_quiet(name, values, region)
    return {**out, 'warnings': warnings}


motion_definition_add.__wrapped__ = _motion_definition_add_quiet
motion_definition_update.__wrapped__ = _motion_definition_update_quiet
_part2_without_warnings = _part2


def _part2() -> list:     # noqa: F811
    out = _part2_without_warnings()
    for op in out:
        if op.id in ('dynamic_mesh.motion_definition.add', 'dynamic_mesh.motion_definition.update') \
                and op.result_schema is not None:
            op.result_schema.setdefault('properties', {}).update(_warnings_property())
    return out


_part2.__wrapped__ = _part2_without_warnings


# DMPHYS phase 4, Q-DMPHYS-11 (2026-11-19), at the tail (FF-H712: :477 is cited): the preset's
# values follow the dialog rules (boundary_presets.check_preset); a value accepted with a physics
# warning is returned as ``warnings`` (the result schema ``one`` declares them).
_moving_boundary_preset_quiet = moving_boundary_preset


def moving_boundary_preset(boundary: str, preset: str, values: dict = None, region: str = '') -> dict:     # noqa: F811
    from .solver_limits import collecting
    with collecting() as warnings:
        out = _moving_boundary_preset_quiet(boundary, preset, values, region)
    return {**out, 'warnings': warnings}


moving_boundary_preset.__wrapped__ = _moving_boundary_preset_quiet


# DMPHYS phase 4, Q-DMPHYS-11 (2026-11-19), at the tail (FF-H712): the preset does not fill the
# six-DoF mass or moments (OpenFOAM 13 reads them with no default, sixDoFRigidBodyMotion.C:129-130).
# The window applies a preset at the page Save, which refuses a rigidBodyMotion boundary whose
# mass or moments are missing or zero (solver_limits.motion_refusals). This operation is its own
# commit, so it refuses the same, with the same sentence and reason, as moving_boundary.update
# does (boundary_rules.update_point_motion). Enter the mass and moments first
# (moving_boundary.update, rigid_body), then apply the preset; it keeps them.
_moving_boundary_preset_uncommitted = _moving_boundary_preset_quiet


def _moving_boundary_preset_quiet(boundary: str, preset: str, values: dict = None,     # noqa: F811
                                  region: str = '') -> dict:
    from . import boundary_presets as bp
    from . import solver_limits as sl
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType

    def fn(motion, root):
        _boundary_motion(motion)
        entry = _boundary_entry(motion, boundary)
        from .shape_rules import check_preset_offered      # SH-019: the preset must fit the boundary
        check_preset_offered(entry, preset)
        bp.applyMovingBoundaryPreset(entry, bp.MovingBoundaryPreset(preset), bp.preset_values(values or {}))
        if entry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
            refusals = sl._six_dof_stored_refusals(entry.rigidBodyMotion)
            if refusals:
                field, text = refusals[0]
                raise rules.DynamicMeshInputError(text, field=field,
                                                  reason=sl.STORED_REASONS.get(text, 'required'))
        return _br().boundary_values(entry)
    out, name = edit(region, fn)
    return {'region': name, 'boundary': out}


moving_boundary_preset.__wrapped__ = _moving_boundary_preset_quiet


# T8-S7 A5-4 (2026-11-23), at the tail (FF-H712): moving_boundary.preset takes the three principal
# moments of inertia (moment_of_inertia) its rigidBody refusal asks for (boundary_presets, its tail).
_part3_no_moments = _part3


def _part3() -> list:     # noqa: F811
    out = _part3_no_moments()
    vec = {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {'type': ['string', 'number']}}
    for op in out:
        if op.id != 'dynamic_mesh.moving_boundary.preset':
            continue
        for p in op.params:
            if p.name == 'values' and isinstance(p.schema, dict):
                p.schema.setdefault('properties', {})['moment_of_inertia'] = dict(vec)
    return out


_part3.__wrapped__ = _part3_no_moments


# T8-M3 F-1 (2026-11-24), at the tail (FF-H712): every edit of a region's motion (motion_type.set,
# motion_solver.set, moving_boundary.update / .preset, ...) is refused, and nothing changes, when it
# leaves rigid body dynamics or six-DoF motion in a named region of a multi-region case
# (rbd_rules.multi_region_rigid_refusal, with the v13 reason and what makes it accepted).
_edit_any_region = edit


def edit(region: str, fn):     # noqa: F811
    from .rbd_rules import multi_region_rigid_refusal

    def checked(motion, root):
        out = fn(motion, root)
        if text := multi_region_rigid_refusal(motion):
            raise rules.DynamicMeshInputError(text, field='mode', reason='multi_region')
        return out
    return _edit_any_region(region, checked)


edit.__wrapped__ = _edit_any_region


# T8-M4 items 1 and 2 (2026-11-24), at the tail (FF-H712): every edit of a motion (motion type, motion
# solver, moving boundary, rigid body, the Topology Tools panel, ...) is refused, and nothing changes, when
# it leaves rigid body motion with the multiphaseEuler module or a refiner paired with a mover or motion
# solver without topoChange (rbd_rules.combination_refusals, with the v13 reason and what makes it
# accepted).
_edit_before_m4 = edit


def edit(region: str, fn):     # noqa: F811
    from .rbd_rules import combination_refusals

    def checked(motion, root):
        out = fn(motion, root)
        for text, reason, field in combination_refusals(motion):
            raise rules.DynamicMeshInputError(text, field=field, reason=reason)
        return out
    return _edit_before_m4(region, checked)


edit.__wrapped__ = _edit_before_m4


# FF-0583 (owner decision 2026-11-24: warn, do not refuse), at the tail (FF-H712): every edit of a motion
# that leaves a mesh-moving motion in a steady run is accepted with rbd_rules.STEADY_MESH_MOTION_WARNING
# (steadyStateDdtScheme.C:322-347: a steady run ignores the mesh-motion flux). The edits that already
# return ``warnings`` (moving_boundary.update / .preset, motion_definition.add / .update) carry it with
# their own; the other edits return ``warnings`` too (returning_warnings; ops_page and ops_s5b, the
# rigid-body page's operations, use it for theirs, so the rule and the sentence are one).
_edit_before_ff0583 = edit


def edit(region: str, fn):     # noqa: F811
    from .rbd_rules import steady_motion_warning
    from .solver_limits import warn

    def warned(motion, root):
        out = fn(motion, root)
        if text := steady_motion_warning(motion):
            warn('mode', text)
        return out
    return _edit_before_ff0583(region, warned)


edit.__wrapped__ = _edit_before_ff0583


def returning_warnings(operations, ids) -> list:
    """``operations`` with the ones in ``ids`` returning the ``warnings`` of the rules run inside (their result
    schema declares it), for the edits that did not collect them before FF-0583."""
    import copy
    import dataclasses
    import functools

    def loud(quiet):
        @functools.wraps(quiet)
        def run(*args, **kwargs):
            from .solver_limits import collecting
            with collecting() as warnings:
                out = quiet(*args, **kwargs)
            return {**out, 'warnings': warnings}
        return run

    out = []
    for op in operations:
        if op.id in ids:
            schema = copy.deepcopy(op.result_schema)
            if schema is not None:
                schema.setdefault('properties', {}).update(_warnings_property())
            op = dataclasses.replace(op, fn=loud(op.fn), result_schema=schema)
        out.append(op)
    return out


_part1_without_warnings = _part1


def _part1() -> list:     # noqa: F811
    return returning_warnings(_part1_without_warnings(), (
        'dynamic_mesh.motion_type.set', 'dynamic_mesh.motion_solver.set', 'dynamic_mesh.simple_mover.set'))


_part1.__wrapped__ = _part1_without_warnings
_part2_before_ff0583 = _part2


def _part2() -> list:     # noqa: F811
    return returning_warnings(_part2_before_ff0583(), (
        'dynamic_mesh.motion_definition.move', 'dynamic_mesh.motion_definition.remove'))


_part2.__wrapped__ = _part2_before_ff0583


# Step O1 (T9, 2026-11-24), at the tail (FF-H712): every edit of a region's motion sets the region's
# `enabled` flag by the page Save's own rule (rules.refresh_enabled: the region moves or carries writer
# output), as dynamic_mesh_page.save does after its panels. Without it an operation such as
# dynamic_mesh.topology.set on a named region with no mover stored a mesh sequence / topology changer /
# distributor on a disabled region motion, which DynamicMesh.motionForRegion hides, and Generate refused
# the case (services/setup_api/rules._dynamic_mesh_refusals, "Open the Dynamic Mesh page and save it").
# The root of a single-region case is written whatever its flag, so only a region motion is refreshed.
_edit_before_enabled_refresh = edit


def edit(region: str, fn):     # noqa: F811
    def refreshed(motion, root):
        out = fn(motion, root)
        if motion is not root:
            rules.refresh_enabled(motion)
        return out
    return _edit_before_enabled_refresh(region, refreshed)


edit.__wrapped__ = _edit_before_enabled_refresh
