# -*- coding: utf-8 -*-
"""Operations of work package S5-2 in the family ``dynamic_mesh``: the rigid-body
dialogs (bodies, joints, restraints, extra options; the solver presets were removed, DMPHYS A1), the
multiValveEngine page, the Topology Tools panel and the read-only panels of the
Dynamic Mesh page.

Every write edits the shared dynamic-mesh model and stores it at ``/dynamicMesh``
in the same command (``ops.edit``); the shared model is put back on any refusal.
The dialogs and panels call the same rules on the page's draft.
"""
from __future__ import annotations

import copy

from ..errors import NotApplicable, NotFound
from ..operations import Operation, Param
from . import rbd_rules as rr
from . import rules
from .ops import FAMILY, _REGION, edit, obj_schema, read, refused, values_result
from .solver_limits import WARNINGS_SCHEMA, collecting

_WERR = ('validation_failed', 'not_found', 'not_applicable', 'persistence_failed')


# ---------------------------------------------------------------------------
# Rigid body dynamics

def _rbd_mode(motion):
    if rules.mode_of(motion) != 'rigid_body_dynamics':
        raise NotApplicable('rigid bodies apply only when the motion type is rigid_body_dynamics '
                            '(dynamic_mesh.motion_type.set)', reason='not_rigid_body_dynamics')
    return motion.rigidBodyDynamics


def _boundaries() -> dict:
    from foamflow.coredb.boundary_db import BoundaryDB
    return {i.data: i.label for i in BoundaryDB.getMovingBodyBoundarySelectorItems()}


def _check_boundaries(values: dict):
    if 'boundaries' not in values:
        return
    offered = _boundaries()
    ids = values['boundaries']
    if not isinstance(ids, list):
        raise rules.DynamicMeshInputError('boundaries: a list of boundary ids', field='boundaries',
                                          reason='not_a_list')
    for b in ids:
        if str(b) not in offered:
            raise rules.DynamicMeshInputError(f'boundary {b!r} cannot belong to a rigid body (offered: '
                                              f'{", ".join(offered)})', field='boundaries', reason='not_offered')
    values['boundaries'] = [str(b) for b in ids]


def _body_index(rbd, name: str) -> int:
    for i, b in enumerate(rbd.bodies):
        if b.name == name:
            return i
    raise NotFound(f'no rigid body {name!r}', reason='unknown_body', names=[b.name for b in rbd.bodies])


def _body_ref(rbd, body, text, field):
    """A parent / merge-with body by name or uuid ('' or None = none), never the body itself."""
    if text in (None, '', rr.NONE_UUID):
        return rr.NONE_UUID
    for b in rbd.bodies:
        if b is not body and (b.name == text or str(b.uuid) == str(text)):
            return str(b.uuid)
    raise rules.DynamicMeshInputError(f'{field}: no other body {text!r}', field=field, reason='unknown_body')


def _body_out(body) -> dict:
    out = rr.body_values(body)
    out['uuid'] = str(body.uuid)
    for d, r in zip(out['restraints'], sorted(body.restraints, key=lambda r: r.order)):
        d['uuid'] = str(r.uuid)
    return out


def body_list(region: str = '') -> dict:
    motion, name = read(region)
    rbd = motion.rigidBodyDynamics
    return {'region': name, 'applies': rules.mode_of(motion) == 'rigid_body_dynamics',
            'bodies': [_body_out(b) for b in rbd.bodies], 'next_name': rr.next_body_name(rbd),
            'boundaries': _boundaries(), 'solver': rr.solver_values(rbd)}


def body_add(values: dict, region: str = '') -> dict:
    def fn(motion, root):
        rbd = _rbd_mode(motion)
        v = dict(values)
        _check_boundaries(v)
        body = rr.new_body(rbd)
        rr.apply_wizard(body, v, {b.name for b in rbd.bodies})
        rbd.bodies.append(body)
        return _body_out(body)
    with collecting() as warnings:
        out, name = edit(region, fn)
    return {'region': name, 'body': out, 'warnings': warnings}


def _restraints(body, dicts) -> list:
    from foamflow.base.dynamic_mesh.restraint import rigidBodyRestraintTypes
    if not isinstance(dicts, list):
        raise rules.DynamicMeshInputError('restraints: a list', field='restraints', reason='not_a_list')
    current = {str(r.uuid): r for r in body.restraints}
    out = []
    for i, d in enumerate(dicts, 1):
        d = dict(d) if isinstance(d, dict) else d
        uid = d.pop('uuid', None) if isinstance(d, dict) else None
        if uid is not None and uid in current and current[uid].restraintType.value == d.get('type'):
            r = copy.deepcopy(current[uid])
            r.order = i
            out.append(rr.apply_restraint(r, d))
        else:
            out.append(rr.build_restraint(d, i, rigidBodyRestraintTypes()))
    return out


def body_update(name: str, values: dict, region: str = '') -> dict:
    def fn(motion, root):
        rbd = _rbd_mode(motion)
        body = rbd.bodies[_body_index(rbd, name)]
        v = dict(values)
        _check_boundaries(v)
        rr.check_keys(v, rr.BODY_KEYS, 'body')
        if 'parent' in v:
            v['parent'] = _body_ref(rbd, body, v['parent'], 'parent')
        if 'merge_with' in v:
            v['merge_with'] = _body_ref(rbd, body, v['merge_with'], 'merge_with')
        joints = None
        if 'joints' in v:
            if not isinstance(v['joints'], list):
                raise rules.DynamicMeshInputError('joints: a list', field='joints', reason='not_a_list')
            joints = [rr.build_joint(j) for j in v.pop('joints')]
        restraints = _restraints(body, v.pop('restraints')) if 'restraints' in v else None
        existing = {b.name for b in rbd.bodies if b is not body}
        rr.apply_body(body, v, existing, joints=joints, restraints=restraints)
        return _body_out(body)
    with collecting() as warnings:
        out, region_ = edit(region, fn)
    return {'region': region_, 'body': out, 'warnings': warnings}


def body_remove(name: str, region: str = '') -> dict:
    def fn(motion, root):
        rbd = _rbd_mode(motion)
        i = _body_index(rbd, name)
        if bad := rr.remove_body_issue(rbd, rbd.bodies[i]):     # SH-007: referenced, with its users
            uuid = str(rbd.bodies[i].uuid)
            users = [b.name for b in rbd.bodies
                     if str(b.parent) == uuid or str(getattr(b, 'mergeWith', '')) == uuid]
            raise rules.DynamicMeshInputError(bad, field='name', reason='body_in_use', users=users)
        del rbd.bodies[i]
        return [b.name for b in rbd.bodies]
    out, region_ = edit(region, fn)
    return {'region': region_, 'bodies': out}


def solver_set(values: dict, region: str = '') -> dict:
    def fn(motion, root):
        rbd = _rbd_mode(motion)
        rr.apply_solver(rbd, values)
        return rr.solver_values(rbd)
    with collecting() as warnings:
        out, name = edit(region, fn)
    return {'region': name, 'values': out, 'warnings': warnings}


def joint_check(joint: dict) -> dict:
    try:
        return {'values': rr.joint_values(rr.build_joint(joint))}
    except rules.DynamicMeshInputError as e:
        raise refused(e) from None


def restraint_check(restraint: dict) -> dict:
    from foamflow.base.dynamic_mesh.restraint import rigidBodyRestraintTypes
    try:
        r = dict(restraint) if isinstance(restraint, dict) else restraint
        if isinstance(r, dict):
            r.pop('uuid', None)
        return {'values': rr.restraint_values(rr.build_restraint(r, 1, rigidBodyRestraintTypes()))}
    except rules.DynamicMeshInputError as e:
        raise refused(e) from None


def extra_options_get(region: str = '') -> dict:
    motion, name = read(region)
    return {'region': name, 'values': rr.extra_options_values(motion.rigidBodyDynamics),
            'applies': rules.mode_of(motion) == 'rigid_body_dynamics',
            'choices': {'mesh_motion': list(rr.MESH_MOTIONS), 'mesh_diffusivity': list(rr.MESH_DIFFUSIVITIES),
                        'ramp.type': list(rr.FUNCTION1_TYPES)}}


def extra_options_set(values: dict, region: str = '') -> dict:
    def fn(motion, root):
        rbd = _rbd_mode(motion)
        rr.apply_extra_options(rbd, values)
        return rr.extra_options_values(rbd)
    out, name = edit(region, fn)
    return {'region': name, 'values': out}


def _vec_schema():
    return {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {'type': ['string', 'number']}}


def _f1_schema(width: int, vector_valued: bool = False):
    return {'type': 'object', 'additionalProperties': False, 'properties': {
        'type': {'type': 'string', 'enum': list(rr.FUNCTION1_TYPES)},
        'constant': _vec_schema() if vector_valued else {'type': ['string', 'number']},
        'table': {'type': 'array', 'items': {'type': 'array', 'minItems': width, 'maxItems': width,
                                             'items': {'type': ['string', 'number']}}}}}


def joint_schema() -> dict:
    return {'type': 'object', 'required': ['type'], 'additionalProperties': False, 'properties': {
        'type': {'type': 'string', 'enum': list(rr.JOINT_TYPES)},
        'direction': _vec_schema(), 'axis': _vec_schema(),
        'motion': {'type': 'object', 'description': 'rotating: the rate in rad/s: type constant (value), table '
                   '(rows [[t, rate]], outOfBounds clamp|repeat|warn|error), sine / square (amplitude, '
                   'frequency, start, level; square: markSpace), polynomial (coeffs), expression (expr, t0, t1)',
                   'properties': {'type': {'type': 'string', 'enum': ['constant', 'table', 'sine', 'square',
                                                                      'polynomial', 'expression']}}},
        'function': {'anyOf': [_f1_schema(2), {'type': 'null'}]}, 'delta': {'type': 'string'}}}


def restraint_schema() -> dict:
    keys = sorted({k for ks in rr.RESTRAINT_KEYS.values() for k in ks})
    props = {'type': {'type': 'string', 'enum': list(rr.RESTRAINT_KEYS)}, 'uuid': {'type': 'string'}}
    for k in keys:
        if k in ('attachment_point', 'anchor_point', 'axis', 'location'):
            props[k] = _vec_schema()
        elif k in ('allow_slack', 'use_boundary_orientation'):
            props[k] = {'type': 'boolean'}
        elif k == 'orientation':
            props[k] = {'type': 'array', 'minItems': 9, 'maxItems': 9, 'items': {'type': ['string', 'number']}}
        elif k == 'force':
            props[k] = _f1_schema(4, vector_valued=True)
        else:
            props[k] = {'type': ['string', 'number']}
    return {'type': 'object', 'required': ['type'], 'additionalProperties': False, 'properties': props}


def body_schema() -> dict:
    text = {'type': ['string', 'number']}
    return {'type': 'object', 'additionalProperties': False, 'properties': {
        'name': {'type': 'string'}, 'parent': {'type': ['string', 'null']},
        'merge_with': {'type': ['string', 'null']}, 'mass': text,
        'center_of_mass': _vec_schema(), 'local_origin': _vec_schema(), 'cuboid_size': _vec_schema(),
        'orientation': {'type': 'array', 'minItems': 9, 'maxItems': 9, 'items': text},
        'moment_of_inertia': {'type': 'array', 'minItems': 6, 'maxItems': 6, 'items': text},
        'boundaries': {'type': 'array', 'items': {'type': 'string'}},
        'deformation_offset': text, 'deformation_distance': text, 'sphere_radius': text,
        'body_type': {'type': 'string', 'enum': list(rr.BODY_TYPES)},
        'joints': {'type': 'array', 'items': joint_schema()},
        'restraints': {'type': 'array', 'items': restraint_schema()}}}


def wizard_schema() -> dict:
    text = {'type': ['string', 'number']}
    return {'type': 'object', 'additionalProperties': False, 'properties': {
        'name': {'type': 'string'}, 'boundaries': {'type': 'array', 'items': {'type': 'string'}},
        'mass': text, 'center_of_mass': _vec_schema(), 'shape': {'type': 'string', 'enum': list(rr.SHAPES)},
        'dim_a': text, 'dim_b': text, 'dim_c': text,
        'cylinder_axis': {'type': 'string', 'enum': list(rr.CYLINDER_AXES)},
        'joint_preset': {'type': 'string', 'enum': list(rr.JOINT_PRESETS)}}}


def _rbd_operations() -> list:
    body_out = {'type': 'object', 'required': ['name', 'uuid'], 'properties': {
        'name': {'type': 'string'}, 'uuid': {'type': 'string'}, 'joints': {'type': 'array'},
        'restraints': {'type': 'array'}}}
    one = {'type': 'object', 'required': ['region', 'body'], 'properties': {
        'region': {'type': 'string'}, 'body': body_out, 'warnings': WARNINGS_SCHEMA}}
    checked = {'type': 'object', 'required': ['values'], 'properties': {'values': {'type': 'object'}}}
    extra = {'type': 'object', 'additionalProperties': False, 'properties': {
        'ramp_enabled': {'type': 'boolean'}, 'ramp': _f1_schema(2), 'point_zones': {'type': 'string'},
        'mesh_motion': {'type': 'string', 'enum': list(rr.MESH_MOTIONS)},
        'mesh_diffusivity': {'type': 'string', 'enum': list(rr.MESH_DIFFUSIVITIES)}}}
    values_out = {'type': 'object', 'required': ['region', 'values'], 'properties': {
        'region': {'type': 'string'}, 'values': {'type': 'object'}, 'applies': {'type': 'boolean'},
        'choices': {'type': 'object'}, 'warnings': WARNINGS_SCHEMA}}
    name_param = Param('name', 'string', description='the body (its name in the Bodies list)')
    page = 'view.setup.dynamic_mesh.dynamic_mesh_page.DynamicMeshPage'
    return [
        Operation('dynamic_mesh.rigid_body.body.list', FAMILY, body_list, (_REGION,),
                  result='object', errors=('not_found',),
                  result_schema={'type': 'object', 'required': ['region', 'applies', 'bodies'], 'properties': {
                      'region': {'type': 'string'}, 'applies': {'type': 'boolean'},
                      'bodies': {'type': 'array', 'items': body_out}, 'next_name': {'type': 'string'},
                      'boundaries': {'type': 'object'}, 'solver': {'type': 'object'}}},
                  description='the Bodies list of a region (rigid body dynamics): each body with the fields of '
                  'its Body dialog, its joints and restraints as plain dicts; the name Add proposes; the '
                  'boundaries a body can own (id: label); the solver and its coefficients'),
        Operation('dynamic_mesh.rigid_body.body.add', FAMILY, body_add,
                  (Param('values', 'object', schema=wizard_schema(),
                         description='the Guided Rigid Body wizard: name (default the name Add proposes), '
                         'boundaries (ids), mass (default 1), center_of_mass (the global centre), shape box | '
                         'cylinder | sphere with dim_a, dim_b, dim_c and cylinder_axis, joint_preset'), _REGION),
                  result='object', result_schema=one, errors=_WERR, reads=True, writes=True,
                  transaction='command',
                  description="Bodies > Add > OK: a body from the wizard's values (the inertia follows the "
                  'shape, the joints the preset); refused with the wizard\'s sentence',
                  source=page + '._addBody'),
        Operation('dynamic_mesh.rigid_body.body.update', FAMILY, body_update,
                  (name_param, Param('values', 'object', schema=body_schema(),
                                     description='keys of the Body dialog to change (texts as typed; parent and '
                                     'merge_with a body name or uuid, empty = none); joints and restraints the '
                                     'whole lists in order (a restraint whose uuid names one of the body keeps '
                                     'its identity)'), _REGION),
                  result='object', result_schema=one, errors=_WERR, reads=True, writes=True,
                  transaction='command',
                  description='Bodies > Edit > OK, with the joint and restraint lists the dialog edits (Add, '
                  'Edit, Move Up / Down, Remove); refused as a whole with the first dialog sentence',
                  source=page + '._editBody'),
        Operation('dynamic_mesh.rigid_body.body.remove', FAMILY, body_remove, (name_param, _REGION),
                  result='object', errors=_WERR, reads=True, writes=True, transaction='command',
                  result_schema={'type': 'object', 'required': ['region', 'bodies'], 'properties': {
                      'region': {'type': 'string'}, 'bodies': {'type': 'array', 'items': {'type': 'string'}}}},
                  description='Bodies > Remove (answered Yes): refused while another body has it as its parent '
                  'or merges with it',
                  source=page + '._removeBody'),
        Operation('dynamic_mesh.rigid_body.solver.set', FAMILY, solver_set,
                  (Param('values', 'object', schema={'type': 'object', 'additionalProperties': False, 'properties': {
                      k: ({'type': 'string', 'enum': ['newmark', 'crankNicolson', 'symplectic']} if k == 'solver'
                          else {'type': ['string', 'number']}) for k in rr.SOLVER_KEYS}},
                         description='keys of the Solver group to change: solver, the coefficients of that solver '
                         '(texts as typed: a number or a $PARAMETER), acceleration_relaxation_factor, '
                         'acceleration_damping_factor'), _REGION),
                  result='object', result_schema=values_out, errors=_WERR, reads=True, writes=True,
                  transaction='command',
                  description="the rigid-body Solver group as the page's Save applies it (the coefficients of the "
                  'other solvers stay as stored)',
                  source=page + '._applyPanels'),
        Operation('dynamic_mesh.rigid_body.joint.check', FAMILY, joint_check,
                  (Param('joint', 'object', schema=joint_schema(),
                         description='a joint as a plain dict: type and the fields of its dialog'),),
                  result='object', result_schema=checked, errors=('validation_failed',),
                  description="the OK of a joint dialog without storing: the dialog's checks and sentences, "
                  'and the joint as it would be kept',
                  source='view.setup.dynamic_mesh.rigid_body_dynamics.joint_dialogs'),
        Operation('dynamic_mesh.rigid_body.restraint.check', FAMILY, restraint_check,
                  (Param('restraint', 'object', schema=restraint_schema(),
                         description='a restraint as a plain dict: type and the fields of its dialog'),),
                  result='object', result_schema=checked, errors=('validation_failed',),
                  description="the OK of a restraint dialog without storing: the dialog's checks and sentences, "
                  'and the restraint as it would be kept',
                  source='view.setup.dynamic_mesh.restraints.restraint_dialogs'),
        Operation('dynamic_mesh.rigid_body.extra_options.get', FAMILY, extra_options_get, (_REGION,),
                  result='object', result_schema=values_out, errors=('not_found',),
                  description='the ramp, point zones and mesh motion of the rigid-body mover'),
        Operation('dynamic_mesh.rigid_body.extra_options.set', FAMILY, extra_options_set,
                  (Param('values', 'object', schema=extra,
                         description='keys to change: ramp_enabled, ramp (constant / table), point_zones '
                         '(space separated), mesh_motion, mesh_diffusivity'), _REGION),
                  result='object', result_schema=values_out, errors=_WERR, reads=True, writes=True,
                  transaction='command',
                  description="the rigid-body extra options as the page's Save applies them",
                  source='view.setup.dynamic_mesh.rigid_body_dynamics.rbd_extra_options'),
    ]


# ---------------------------------------------------------------------------
# Topology Tools panel

def _tr():
    from . import topology_rules
    return topology_rules


def topology_get(region: str = '') -> dict:
    tr = _tr()
    motion, name = read(region)
    return {'region': name, 'values': tr.topology_values(motion), 'choices': {k: list(v) for k, v in tr.CHOICES.items()},
            'advisories': tr.advisories(motion), 'zone_line_help': tr.ZONE_LINE_HELP}


def topology_set(values: dict, region: str = '') -> dict:
    tr = _tr()

    def fn(motion, root):
        tr.apply_topology(motion, values)
        return tr.topology_values(motion), tr.advisories(motion)
    (out, notes), name = edit(region, fn)
    return {'region': name, 'values': out, 'advisories': notes}


def _topology_operations() -> list:
    tr = _tr()
    schema = obj_schema(tr.KEYS, flags=tr.FLAG_KEYS, enums=tr.CHOICES)
    result = values_result({'type': 'object'})
    result['properties']['advisories'] = {'type': 'array', 'items': {'type': 'string'}}
    result['properties']['zone_line_help'] = {'type': 'string'}
    return [
        Operation('dynamic_mesh.topology.get', FAMILY, topology_get, (_REGION,),
                  result='object', result_schema=result, errors=('not_found',),
                  description='the Topology Tools panel of a region: topoChanger (meshToMesh / refiner), mesh '
                  'sequence, generated zones (one line per zone, see zone_line_help), distributor, mover '
                  'velocity fields, as the panel shows them; its advisory notes'),
        Operation('dynamic_mesh.topology.set', FAMILY, topology_set,
                  (Param('values', 'object', schema=schema,
                         description='keys of the panel to change, texts as typed (a key left out keeps what '
                         'the panel shows); zones: the Generated Zones text, one zone per line'), _REGION),
                  result='object', result_schema=result, errors=('validation_failed', 'not_found',
                                                                 'persistence_failed'),
                  reads=True, writes=True, transaction='command',
                  description="the Topology Tools panel as the page's Save applies it; refused as a whole with "
                  "the panel's sentence",
                  source='view.setup.dynamic_mesh.topology_tools_panel.TopologyToolsPanel.apply'),
    ]


# ---------------------------------------------------------------------------
# multiValveEngine page

def _er():
    from . import engine_rules
    return engine_rules


def _engine_mode(motion):
    if rules.mode_of(motion) != 'multi_valve_engine':
        raise NotApplicable('the engine page applies only when the motion type is multi_valve_engine '
                            '(dynamic_mesh.motion_type.set)', reason='not_multi_valve_engine')


def engine_get(region: str = '') -> dict:
    er = _er()
    motion, name = read(region)
    _engine_mode(motion)
    return {'region': name, 'values': er.engine_values(motion), 'choices': {k: list(v) for k, v in er.CHOICES.items()},
            'new_valve': er.valve_values(er.new_valve(motion.multiValveEngine.valves))}


def engine_set(values: dict, region: str = '') -> dict:
    er = _er()

    def fn(motion, root):
        _engine_mode(motion)
        er.apply_engine(motion, values)
        return er.engine_values(motion)
    out, name = edit(region, fn)
    return {'region': name, 'values': out}


def engine_valve_check(valve: dict, others: list = ()) -> dict:
    """The Valve dialog's OK on its own: ``valve`` over what Add Valve opens with next to ``others``."""
    er = _er()
    try:
        vd = er.merged_valve(valve, er.new_valve_values([str(n).strip() for n in (others or [])]))
        if bad := er.valve_issue(vd, [str(n).strip() for n in (others or [])]):
            raise rules.DynamicMeshInputError(bad, field='valve')
        return {'values': vd}   # the texts as typed: Save builds the valve from them, as the dialog does
    except rules.DynamicMeshInputError as e:
        raise refused(e) from None


def _table_schema(width: int, flags=()) -> dict:
    return {'type': 'array', 'items': {'type': 'array', 'maxItems': width, 'items': {}},
            'description': f'rows of up to {width} cells (texts; ' + (f'cell {flags[0] + 1} true / false' if flags
                                                                     else 'as typed') + ')'}


def valve_schema() -> dict:
    er = _er()
    props = {k: {'type': 'string'} for k in er.VALVE_TEXT_KEYS}
    props['out_of_bounds'] = {'type': 'string', 'enum': list(er.OUT_OF_BOUNDS)}
    props['rows'] = _table_schema(2)
    props['moving_zones'] = props['frozen_zones'] = {'type': 'array', 'items': {'type': 'string'}}
    return {'type': 'object', 'properties': props, 'additionalProperties': False}


def engine_schema() -> dict:
    er = _er()
    schema = obj_schema(er.TEXT_KEYS + er.FLAG_KEYS + tuple(er.CHOICES), flags=er.FLAG_KEYS, enums=er.CHOICES)
    schema['properties']['piston_rows'] = _table_schema(2)
    schema['properties']['zones'] = _table_schema(9, flags=(6,))
    schema['properties']['mesh_sequence_events'] = _table_schema(5)
    schema['properties']['valves'] = {'type': 'array', 'items': valve_schema()}
    return schema


def _engine_operations() -> list:
    result = values_result({'type': 'object'})
    result['properties']['new_valve'] = valve_schema()
    return [
        Operation('dynamic_mesh.engine.get', FAMILY, engine_get, (_REGION,),
                  result='object', result_schema=result, errors=('not_found', 'not_applicable'),
                  description='the multiValveEngine page of a region as it shows: sliding / liner patches, '
                  'piston (crank-connecting-rod or table law), valves, meshToMesh topoChanger, mesh sequence, '
                  'generated zones; new_valve: what Add Valve opens with'),
        Operation('dynamic_mesh.engine.set', FAMILY, engine_set,
                  (Param('values', 'object', schema=engine_schema(),
                         description='keys of the page to change, texts as typed (a key left out keeps what the '
                         'page shows); valves: the whole list (a valve equal to the one shown at its place is '
                         'kept as stored; another passes the Valve dialog check); a topoChanger, zones or mesh '
                         'sequence equal to what is shown leaves what the Topology Tools panel wrote'), _REGION),
                  result='object', result_schema=values_result({'type': 'object'}),
                  errors=_WERR, reads=True, writes=True, transaction='command',
                  description="the engine page as the Dynamic Mesh page's Save applies it; refused as a whole "
                  "with the page's sentence",
                  source='view.setup.dynamic_mesh.multivalve_engine.engine_page.MultiValveEnginePage'),
        Operation('dynamic_mesh.engine.valve.check', FAMILY, engine_valve_check,
                  (Param('valve', 'object', schema=valve_schema(),
                         description="the Valve dialog's fields (a key left out: what Add Valve opens with)"),
                   Param('others', 'array', required=False, default=[],
                         description='names of the other valves (a name must be unique)')),
                  result='object', result_schema={'type': 'object', 'properties': {'values': valve_schema()}},
                  errors=('validation_failed',),
                  description="the Valve dialog's OK: the valve as it is kept, or refused with the dialog's "
                  "sentence; writes nothing (dynamic_mesh.engine.set stores the valves)",
                  source='view.setup.dynamic_mesh.multivalve_engine.engine_page.ValveDialog.accept'),
    ]


# ---------------------------------------------------------------------------
# Read-only panels: the dynamicMeshDict preview

def dict_preview_get(region: str = '') -> dict:
    from . import readout_rules
    _, name = read(region)
    generated, text = readout_rules.dict_preview(name)
    return {'region': name, 'generated': generated, 'text': text}


def _readout_operations() -> list:
    return [
        Operation('dynamic_mesh.dict_preview.get', FAMILY, dict_preview_get, (_REGION,),
                  result='object',
                  result_schema={'type': 'object', 'properties': {
                      'region': {'type': 'string'}, 'generated': {'type': 'boolean'}, 'text': {'type': 'string'}}},
                  errors=('not_found',),
                  description='the dynamicMeshDict the case write produces for a region, as the Dictionary '
                  'Preview panel shows it (its Refresh); generated false: the text is the reason it failed',
                  source='view.setup.dynamic_mesh.dict_preview_panel.DictPreviewPanel.refresh'),
    ]


def operations() -> list:
    return _rbd_operations() + _topology_operations() + _engine_operations() + _readout_operations()


# DMPHYS phase 7, Q-DMPHYS-18 (2026-11-20): the Valve dialog's OK refuses a blank valve axis as
# 'required' (movingObject.C:273), the sentence engine_rules.valve_issue gives the dialog.
_engine_valve_check_axis_entered = engine_valve_check


def engine_valve_check(valve: dict, others: list = ()) -> dict:     # noqa: F811
    er = _er()
    try:
        names = [str(n).strip() for n in (others or [])]
        vd = er.merged_valve(valve, er.new_valve_values(names))
        if er.valve_issue(vd, names) == er.VALVE_AXIS_REQUIRED:
            raise rules.DynamicMeshInputError(er.VALVE_AXIS_REQUIRED, field='valve', reason='required')
    except rules.DynamicMeshInputError as e:
        raise refused(e) from None
    return _engine_valve_check_axis_entered(valve, others)


engine_valve_check.__wrapped__ = _engine_valve_check_axis_entered


# T8-S7 A5-1 (2026-11-23), at the tail (FF-H712): the Guided Rigid Body wizard asks for the mesh
# deformation range (Offset from surface, Outer Distance); OpenFOAM 13 reads both with no default
# (rigidBodyMeshMotion.C:120-121), so dynamic_mesh.rigid_body.body.add takes and requires them
# (rbd_rules.apply_wizard, its tail).
_wizard_schema_no_range = wizard_schema


def wizard_schema() -> dict:     # noqa: F811
    out = _wizard_schema_no_range()
    text = {'type': ['string', 'number']}
    out['properties'].update(deformation_offset=dict(text), deformation_distance=dict(text))
    return out


wizard_schema.__wrapped__ = _wizard_schema_no_range


# T8-S7 A5-5 (2026-11-23), at the tail (FF-H712): a body added or changed while local-window
# remeshing is on is refused when the remesh zones fail their rules, with the generation's sentence
# (case_zones.choice_refusal), inside the same edit, so nothing changes when it refuses.
import contextvars as _contextvars

_ZONE_CHECK = _contextvars.ContextVar('rbd_zone_check', default=False)
_edit_unzoned = edit


def _remesh_choice_check(motion, root) -> None:
    from foamflow.services.dynamic_mesh.remesh.case_zones import choice_refusal
    region = getattr(motion, 'region', '') or ''
    if text := choice_refusal(root, region if motion is not root else ''):
        raise rules.DynamicMeshInputError(text, field='boundaries', reason='remesh_zones_ineligible')


def edit(region: str, fn):     # noqa: F811
    if not _ZONE_CHECK.get():
        return _edit_unzoned(region, fn)

    def checked(motion, root):
        out = fn(motion, root)
        _remesh_choice_check(motion, root)
        return out
    return _edit_unzoned(region, checked)


edit.__wrapped__ = _edit_unzoned


def _zone_checked(op):
    import functools

    @functools.wraps(op)
    def run(*args, **kwargs):
        token = _ZONE_CHECK.set(True)
        try:
            return op(*args, **kwargs)
        finally:
            _ZONE_CHECK.reset(token)
    return run


body_add = _zone_checked(body_add)
body_update = _zone_checked(body_update)


# FF-0583 (2026-11-24), at the tail (FF-H712): these edits return the ``warnings`` of the rules run inside
# ``edit`` (rbd_rules.steady_motion_warning); the others of this module already did.
_operations_before_ff0583 = operations


def operations() -> list:     # noqa: F811
    from .ops import returning_warnings
    return returning_warnings(_operations_before_ff0583(), (
        'dynamic_mesh.rigid_body.body.remove', 'dynamic_mesh.rigid_body.extra_options.set',
        'dynamic_mesh.topology.set', 'dynamic_mesh.engine.set'))


operations.__wrapped__ = _operations_before_ff0583
