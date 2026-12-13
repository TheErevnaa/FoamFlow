# -*- coding: utf-8 -*-
"""Operations of the Initialization page (``solution/initialization/
initialization_page.py`` and its region tabs ``initialization_widget.py``,
work package S4-4). The rules are ``page_rules.py``; the page calls the same
functions.

* ``initialization.page.get``: what the page shows and offers (the Method
  group, the potential-flow options and patch rows, the ABL step, each region
  tab's boxes, seeds, additional fields, imported fields, the "Compute from"
  boundaries and the section list, whether Initialize is available).
* ``initialization.page.save``: the page's own save for the values given
  (everything left out keeps what is stored). The checks run in the page's
  order with its texts (``validation_failed``); a choice the page does not
  offer now (Hybrid on a multi-region case, Write Phi on a case folder that
  cannot hold Phi and phi, a disabled or hidden box) is refused per field:
  ``validation_failed`` with field code ``not_applicable``.
  The region initial values and every block are written in one transaction.
* ``initialization.imported_fields.set``: the Imported Fields group of one
  region (the folder is a ``path`` parameter).
* ``initialization.compute_from_boundary``: what "Compute from" puts in the
  boxes (nothing is written; pass the values to the save).
* ``initialization.initialize`` (destructive, long running; plan
  ``initialization.initialize.plan``): the Initialize button after a save;
  how it ended comes back as the progress dialog's closing text.
* ``initialization.section.delete`` (destructive) and
  ``initialization.section.display`` (the eye, through the open window).

* ``initialization.map_fields.get`` / ``.set``: the Map Fields group
  ("Initialize From Previous Case") of one region (the source case is a
  ``path`` parameter). Offered since the owner's fix of 2026-11-18 (the
  page's save used to fail whenever the group was checked or stored).
"""
from __future__ import annotations

from ..errors import (ExecutionFailed, FieldError, NotApplicable, NotFound, PreconditionFailed,
                      ValidationFailed)
from ..operations import Operation, Param
from ..shell.kit import live
from . import page_rules as rules

FAMILY = 'initialization'
SRC = 'view.solution.initialization.'

_STR_MAP = {'type': 'object', 'additionalProperties': {'type': 'string'}}
_BOOL_MAP = {'type': 'object', 'additionalProperties': {'type': 'boolean'}}
_VALUES = {'type': 'object', 'properties': {k: {'type': ['string', 'null']} for k in rules.VALUES},
           'additionalProperties': False}
_REGION = {'type': 'object', 'additionalProperties': False, 'properties': {
    'region': {'type': 'string'}, 'title': {'type': 'string'},
    'values': _VALUES, 'editable': _BOOL_MAP,
    'seeds': _STR_MAP, 'seeds_editable': _BOOL_MAP,
    'scalar_fields': _STR_MAP,
    'vector_fields': {'type': 'object', 'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}},
    'vector_fields_shown': {'type': 'boolean'},
    'imported_fields': {'type': 'object', 'additionalProperties': False, 'properties': {
        'source_directory': {'type': 'string'}, 'fields': {'type': 'string'}}},
    'map_fields': {'type': 'object', 'additionalProperties': False, 'properties': {
        'enabled': {'type': 'boolean'}, 'source_case': {'type': 'string'}, 'source_time': {'type': 'string'},
        'consistent': {'type': 'boolean'}, 'map_lagrangian': {'type': 'boolean'}}},
    'compute_from': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'properties': {
        'bcid': {'type': 'integer'}, 'name': {'type': 'string'}}}},
    'sections': {'type': 'array', 'items': {'type': 'string'}}}}
_PF = {'type': 'object', 'additionalProperties': False, 'properties': {
    'hybrid': {'type': 'boolean'}, 'non_orthogonal_correctors': {'type': 'integer'},
    'write_phi': {'type': 'boolean'}, 'initialise_ubcs': {'type': 'boolean'}, 'write_p': {'type': 'boolean'},
    'patches': _STR_MAP}}
_ABL = {'type': 'object', 'additionalProperties': False, 'properties': {
    'enabled': {'type': 'boolean'}, 'outlet_patches': {'type': 'string'}}}
_PAGE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'regions': {'type': 'array', 'items': _REGION},
    'potential_flow': _PF,
    'offered': {'type': 'object', 'additionalProperties': False, 'properties': {
        'hybrid': {'type': 'boolean', 'description': 'the Hybrid choice is shown'},
        'hybrid_enabled': {'type': 'boolean'}, 'hybrid_note': {'type': 'string'},
        'write_phi': {'type': 'boolean'}, 'write_p': {'type': 'boolean'},
        'map_fields': {'type': 'boolean', 'description': 'the Map Fields group is offered '
                       '(initialization.map_fields.set)'}}},
    'atm_boundary_layer': _ABL,
    'initialize': {'type': 'object', 'additionalProperties': False, 'properties': {
        'available': {'type': 'boolean'}, 'solver_active': {'type': 'boolean'}}},
    'out_of_date': {'type': 'object', 'additionalProperties': False, 'properties': {
        'stale': {'type': 'boolean'}, 'notice': {'type': 'string'}}}}}

SEED_FIELDS = {field: leaf for leaf, (_label, field) in rules.SEEDS.items()}
TURBULENCE_KEYS = ('scale_of_velocity', 'turbulent_intensity', 'turbulent_viscosity_ratio', 'intermittency',
                   'momentum_thickness_re', 'reynolds_stress')


# --------------------------------------------------------------------------- reads
def _db():
    from ..transaction import require_case
    return require_case()


def _fluid(rname) -> bool:
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    return bool(MaterialDB.isFluid(RegionDB.getMaterial(rname)))


def _checked_enabled() -> dict:
    """{value key: the box is enabled} as the tab's checks see it (the
    turbulence group disables its boxes for a laminar / inviscid case)."""
    st = rules.box_states()
    if not rules.turbulence_group_enabled():
        st.update({k: False for k in TURBULENCE_KEYS})
    return st


def _editable(rname, checked) -> dict:
    """{value key: a box the user can type in}: enabled and shown (a solid
    region shows no velocity, pressure or turbulence)."""
    fluid = _fluid(rname)
    out = dict(checked)
    for k in ('x_velocity', 'y_velocity', 'z_velocity', 'pressure') + TURBULENCE_KEYS:
        out[k] = out[k] and fluid
    return out


def _seeds_editable(rname) -> dict:
    shown = rules.seeds_shown()
    ok = rules.turbulence_group_enabled() and _fluid(rname)
    return {field: bool(ok and shown[leaf]) for leaf, (_l, field) in rules.SEEDS.items()}


def _region_state(db, rname, title, checked) -> dict:
    iv = rules.initial_values_read(db, rname)
    seeds = iv.pop('seeds')
    extra = rules.additional_fields_read(rname)
    vshown = rules.vector_fields_shown(rname=rname)
    return {'region': rname, 'title': title, 'values': iv, 'editable': _editable(rname, checked),
            'seeds': {rules.SEEDS[leaf][1]: text for leaf, text in seeds.items()},
            'seeds_editable': _seeds_editable(rname),
            'scalar_fields': extra['scalar_fields'],
            'vector_fields': extra['vector_fields'] if vshown else {}, 'vector_fields_shown': vshown,
            'imported_fields': rules.imported_fields_read(db, rname),
            'map_fields': rules.map_fields_read(db, rname),
            'compute_from': [{'bcid': int(b), 'name': n} for b, n in rules.compute_from_choices(db, rname)],
            'sections': rules.section_names(db, rname)}


def _potential_flow_state(db) -> tuple:
    """(choices as the page loads them, what it offers)."""
    from ..inputs import potential_patches
    first = rules.regions(db)[0]
    pf = rules.potential_flow_read(db, first)
    hy = rules.hybrid_availability(db)
    write_phi = rules.write_phi_offered()
    # FF-0366: the offer follows the solver module whether or not a block is stored (FA-RL1-7).
    write_p = rules.write_p_offered()
    names = [n for _, n, _ in db.getBoundaryConditions(first)]
    out = {'hybrid': bool(pf['hybrid']) and hy['enabled'],
           'non_orthogonal_correctors': int(pf['non_orthogonal_correctors']),
           'write_phi': bool(pf.get('write_phi')) and write_phi,
           'initialise_ubcs': bool(pf.get('initialise_ubcs')),
           'write_p': bool(pf.get('write_p')) and write_p,
           'patches': potential_patches.read(db, first, names)}
    offered = {'hybrid': hy['shown'], 'hybrid_enabled': hy['enabled'], 'hybrid_note': hy['note'],
               'write_phi': write_phi, 'write_p': write_p, 'map_fields': True}
    return out, offered


def page_get() -> dict:
    db = _db()
    checked = _checked_enabled()
    pf, offered = _potential_flow_state(db)
    stale, notice = rules.out_of_date()
    workflow = rules.facade()
    return {'regions': [_region_state(db, r, t, checked) for r, t in rules.tabs(db)],
            'potential_flow': pf, 'offered': offered,
            'atm_boundary_layer': rules.atm_boundary_layer_read(rules.regions(db)[0]),
            'initialize': {'available': rules.initialize_available(workflow),
                           'solver_active': rules.solver_active(workflow)},
            'out_of_date': {'stale': bool(stale), 'notice': notice}}


# --------------------------------------------------------------------------- save
def _text(value, field):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValidationFailed(errors=[FieldError(field, 'wrong_type', 'a text or a number is expected')])
    return value if isinstance(value, str) else repr(value)


def _hidden(field: str, why: str):
    """A value for a box the page hides or does not offer now: refused per
    field (validation_failed, field code not_applicable; API_CONVENTIONS 4.3)."""
    raise ValidationFailed(errors=[FieldError(field, 'not_applicable', why)])


def _number_code(text) -> str:
    """The field code of a refused number box: not_a_number for text that is
    not a finite number, else out_of_range (the box's limits)."""
    import math
    try:
        return 'out_of_range' if math.isfinite(float(str(text).strip())) else 'not_a_number'
    except ValueError:
        return 'not_a_number'


def _unknown(given: dict, allowed, base: str) -> list:
    return [FieldError(f'{base}.{k}', 'unknown_field', f'{k!r} is not one of {sorted(allowed)}')
            for k in given if k not in allowed]


def _merge_pf(state, offered, given) -> dict:
    if given is None:
        return state
    errors = _unknown(given, _PF['properties'], 'potential_flow')
    if errors:
        raise ValidationFailed(errors=errors)
    pf = dict(state)
    for key in ('hybrid', 'write_phi', 'initialise_ubcs', 'write_p'):
        if key in given:
            if not isinstance(given[key], bool):
                raise ValidationFailed(errors=[FieldError(f'potential_flow.{key}', 'wrong_type',
                                                          'true or false is expected')])
            pf[key] = given[key]
    if given.get('hybrid') and not offered['hybrid_enabled']:
        _hidden('potential_flow.hybrid',
                offered['hybrid_note'] or 'Hybrid initialization is not offered for this case')
    if given.get('write_phi') and not offered['write_phi']:
        _hidden('potential_flow.write_phi', 'Write Phi is not offered: the case folder cannot hold Phi and phi')
    if given.get('write_p') and not offered['write_p']:
        _hidden('potential_flow.write_p', "Also write pressure is not offered: the solver module does not read "
                "potentialFoam's kinematic p")
    if 'non_orthogonal_correctors' in given:
        n = given['non_orthogonal_correctors']
        lo, hi = rules.NON_ORTHO_RANGE
        if isinstance(n, bool) or not isinstance(n, int) or not lo <= n <= hi:
            raise ValidationFailed(errors=[FieldError('potential_flow.non_orthogonal_correctors', 'out_of_range',
                                                      f'an integer from {lo} to {hi} is expected')])
        pf['non_orthogonal_correctors'] = n
    if 'patches' in given:
        from ..inputs import potential_patches
        patches = given['patches']
        if not isinstance(patches, dict):
            raise ValidationFailed(errors=[FieldError('potential_flow.patches', 'wrong_type',
                                                      '{patch name: choice} is expected')])
        errors = [FieldError(f'potential_flow.patches.{k}', 'unknown_field', f'no patch {k!r}')
                  for k in patches if k not in state['patches']]
        errors += [FieldError(f'potential_flow.patches.{k}', 'not_a_choice',
                              f'{v!r} is not one of {list(potential_patches.CHOICES)}')
                   for k, v in patches.items() if k in state['patches'] and v not in potential_patches.CHOICES]
        if errors:
            raise ValidationFailed(errors=errors)
        pf['patches'] = {**state['patches'], **patches}
    return pf


_REGION_KEYS = ('values', 'seeds', 'scalar_fields', 'vector_fields')


def _merge_region(state, given, base) -> dict:
    errors = _unknown(given, _REGION_KEYS, base)
    if errors:
        raise ValidationFailed(errors=errors)
    out = {'values': {k: (v if v is not None else '') for k, v in state['values'].items()},
           'seeds': dict(state['seeds']), 'scalar_fields': dict(state['scalar_fields']),
           'vector_fields': dict(state['vector_fields'])}
    values = given.get('values') or {}
    errors = _unknown(values, rules.VALUES, base + '.values')
    seeds = given.get('seeds') or {}
    errors += _unknown(seeds, SEED_FIELDS, base + '.seeds')
    if errors:
        raise ValidationFailed(errors=errors)
    for k, v in values.items():
        if not state['editable'][k]:
            _hidden(f'{base}.values.{k}', f'{rules.VALUES[k][1]} is not shown or not enabled for this region')
        out['values'][k] = _text(v, f'{base}.values.{k}')
    for f, v in seeds.items():
        if not state['seeds_editable'][f]:
            _hidden(f'{base}.seeds.{f}', f'the {f} seed is not offered for this turbulence model')
        out['seeds'][f] = _text(v, f'{base}.seeds.{f}')
    if 'scalar_fields' in given:
        sf = given['scalar_fields']
        if not isinstance(sf, dict):
            raise ValidationFailed(errors=[FieldError(base + '.scalar_fields', 'wrong_type',
                                                      '{field name: value} is expected')])
        out['scalar_fields'] = {k: _text(v, f'{base}.scalar_fields.{k}') for k, v in sf.items()}
    if 'vector_fields' in given:
        if not state['vector_fields_shown']:
            _hidden(base + '.vector_fields', 'additional vector fields are read only by the multiphaseEuler writer')
        vf = given['vector_fields']
        if not isinstance(vf, dict) or any(not isinstance(v, (list, tuple)) or len(v) != 3 for v in vf.values()):
            raise ValidationFailed(errors=[FieldError(base + '.vector_fields', 'wrong_type',
                                                      '{field name: [x, y, z]} is expected')])
        out['vector_fields'] = {k: [_text(c, f'{base}.vector_fields.{k}') or '0' for c in v]
                                for k, v in vf.items()}
    return out


def _check_region(db, rname, merged, state, checked, base) -> None:
    """The tab's checks, in its order and with its texts (the shared inputs
    are checked by their own commands; Map Fields by initialization.map_fields.set)."""
    msg = rules.check_additional_fields(merged['scalar_fields'], merged['vector_fields'])
    if msg:
        raise ValidationFailed(errors=[FieldError(base + '.scalar_fields', 'schema_refused', msg)])
    imp = state['imported_fields']
    msg = rules.check_imported_fields(imp['source_directory'], imp['fields'])
    if msg:
        raise ValidationFailed(errors=[FieldError(base + '.imported_fields', 'schema_refused', msg)])
    label = rules.region_label(rname)
    for key, (_leaf, name, limits) in rules.VALUES.items():
        if key in rules.CHECKED_WHEN_ENABLED and not checked.get(key, True):
            continue
        text = merged['values'][key]
        if key == 'reynolds_stress':
            text = text or '0'
        try:
            rules._pfloat(text, f'{name} of region [{label}]', **limits)
        except ValueError as e:
            raise ValidationFailed(errors=[FieldError(f'{base}.values.{key}', _number_code(text), str(e))]) from e
    # FF-0362: a filled-in seed is a number; the reader drops any other text and derives the
    # field instead (coredb_reader._statedInitialValue), so it is refused here with the reason.
    import math
    for _leaf, (seed_label, field) in rules.SEEDS.items():
        text = (merged['seeds'].get(field) or '').strip()
        if not text or not state['seeds_editable'].get(field):
            continue
        try:
            if math.isfinite(float(text)):
                continue
        except ValueError:
            pass
        raise ValidationFailed(errors=[FieldError(
            f'{base}.seeds.{field}', 'not_a_number',
            f'{seed_label} of region [{label}] must be a number (leave it blank to derive it)')])


def page_save(potential_flow=None, atm_boundary_layer=None, regions=None) -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    regions = regions or {}
    if not isinstance(regions, dict):
        raise ValidationFailed(errors=[FieldError('regions', 'wrong_type', '{region: values} is expected')])
    checked = _checked_enabled()
    tabs = rules.tabs(db)
    names = [r for r, _t in tabs]
    missing = [r for r in regions if r not in names]
    if missing:
        raise NotFound(f'no region {missing[0]!r}', field='regions')
    states = {r: _region_state(db, r, t, checked) for r, t in tabs}
    pf_state, offered = _potential_flow_state(db)
    pf = _merge_pf(pf_state, offered, potential_flow)
    abl = rules.atm_boundary_layer_read(rules.regions(db)[0])
    if atm_boundary_layer is not None:
        errors = _unknown(atm_boundary_layer, _ABL['properties'], 'atm_boundary_layer')
        if errors:
            raise ValidationFailed(errors=errors)
        if 'enabled' in atm_boundary_layer:
            abl['enabled'] = bool(atm_boundary_layer['enabled'])
        if 'outlet_patches' in atm_boundary_layer:
            abl['outlet_patches'] = _text(atm_boundary_layer['outlet_patches'], 'atm_boundary_layer.outlet_patches')
    merged = {r: _merge_region(states[r], regions.get(r) or {}, f'regions.{r}') for r in names}
    for r in names:
        _check_region(db, r, merged[r], states[r], checked, f'regions.{r}')

    first = names[0]
    # One code path (D-RED W2, 2026-11-19): the patch rows are written by the
    # inputs.potential_patches.set body after the block (below); their plan here only decides
    # whether an absent block is stored, and its steps are cut from the block's tail.
    patch_steps = rules.patch_steps(db, first, pf['patches'])
    block = rules.potential_flow_steps(db, pf, patch_steps)
    steps = block[:len(block) - len(patch_steps)]
    steps += rules.atm_boundary_layer_steps(db, abl['enabled'], abl['outlet_patches'])
    patches = []
    for r in names:
        m, st = merged[r], states[r]
        stored = rules.additional_fields_read(r)
        steps += rules.additional_fields_steps(r, None, m['scalar_fields'],
                                               m['vector_fields'] if st['vector_fields_shown'] else {},
                                               bool(stored['scalar_fields']), bool(stored['vector_fields']))
        steps += rules.seed_steps(db, r, {SEED_FIELDS[f]: t for f, t in m['seeds'].items()})
        try:
            patches.append(rules.initial_values_patch(r, m['values']))
        except ValueError as e:
            raise ValidationFailed(errors=[FieldError(f'regions.{r}.values', 'schema_refused', str(e))]) from e
    rules.apply_patches(db, patches)
    rules.apply_in_command(db, steps)
    if isinstance(potential_flow, dict) and 'patches' in potential_flow:
        # as the fractions, scalars and species bodies run when given; patches not given keep
        # their stored rows (the plan would only set each to what it holds)
        from ..inputs import potential_patches
        potential_patches.set_(first, pf['patches'])
    return page_get()


def imported_fields_set(region: str, source_directory: str = '', fields: str = '') -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    if region not in [r for r, _t in rules.tabs(db)]:
        raise NotFound(f'no region {region!r}', field='region')
    msg = rules.check_imported_fields(source_directory, fields)
    if msg:
        raise ValidationFailed(errors=[FieldError('source_directory', 'schema_refused', msg)])
    rules.apply_in_command(db, rules.imported_fields_steps(db, region, source_directory, fields))
    return rules.imported_fields_read(db, region)


def _display_kwargs(visible=True, **kwargs) -> dict:
    """initialization.section.display: the window's eye takes ``on``."""
    return dict(kwargs, on=visible)


# --------------------------------------------------------------------------- map fields
_MAP = {'type': 'object', 'additionalProperties': False, 'properties': {
    'region': {'type': 'string'}, 'enabled': {'type': 'boolean'}, 'source_case': {'type': 'string'},
    'source_time': {'type': 'string'}, 'consistent': {'type': 'boolean'}, 'map_lagrangian': {'type': 'boolean'}}}


def _map_region(db, region):
    if region not in [r for r, _t in rules.tabs(db)]:
        raise NotFound(f'no region {region!r}', field='region')


def map_fields_get(region: str) -> dict:
    db = _db()
    _map_region(db, region)
    return dict(rules.map_fields_read(db, region), region=region)


def map_fields_set(region: str, enabled=None, source_case=None, source_time=None, consistent=None,
                   map_lagrangian=None) -> dict:
    """The group's boxes and the page's save: values left out keep what the
    group shows; the page's checks and texts; the block written as the page
    writes it (off and never configured: nothing)."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    _map_region(db, region)
    values = rules.map_fields_read(db, region)
    for key, value in (('enabled', enabled), ('source_case', source_case), ('source_time', source_time),
                       ('consistent', consistent), ('map_lagrangian', map_lagrangian)):
        if value is not None:
            values[key] = value
    msg = rules.check_map_fields(values['enabled'], values['source_case'], values['source_time'])
    if msg:
        field = 'source_time' if msg.startswith('Source time') else 'source_case'
        raise ValidationFailed(errors=[FieldError(field, 'schema_refused', msg)])
    rules.apply_in_command(db, rules.map_fields_steps(db, region, values))
    return dict(rules.map_fields_read(db, region), region=region)


# --------------------------------------------------------------------------- compute from
def compute_from_boundary(region: str, boundary: str, values=None) -> dict:
    from foamflow.coredb.coredb_reader import CoreDBReader
    db = _db()
    if region not in [r for r, _t in rules.tabs(db)]:
        raise NotFound(f'no region {region!r}', field='region')
    offered = dict((n, b) for b, n in rules.compute_from_choices(db, region))
    if boundary not in offered:
        names = [n for _, n, _ in db.getBoundaryConditions(region)]
        if boundary in names:
            _hidden('boundary', f'"Compute from" offers only {list(rules.COMPUTE_FROM_TYPES)} boundaries')
        raise NotFound(f'no boundary {boundary!r} in region {region!r}', field='boundary')
    texts = {k: (v if v is not None else '') for k, v in rules.initial_values_read(db, region).items()
             if k != 'seeds'}
    for k, v in (values or {}).items():
        if k not in rules.VALUES:
            raise ValidationFailed(errors=[FieldError(f'values.{k}', 'unknown_field', f'{k!r} is not a box')])
        texts[k] = _text(v, f'values.{k}')
    put: dict = {}
    try:
        got = rules.compute_from_boundary(CoreDBReader(), region, offered[boundary], texts,
                                          lambda k, t: put.__setitem__(k, t))
    except ValueError as e:
        # the stored boundary cannot be read (a zero flow direction): the tab's
        # slot raises and the boxes stay as they were (recorded defect)
        raise PreconditionFailed(str(e), reason='boundary_unreadable') from e
    out = {'region': region, 'boundary': boundary, 'values': put, 'refused': got['refused']}
    out.update(_shared_inputs(db, offered[boundary], got['load']))
    return out


def _shared_inputs(db, bcid, load) -> dict:
    """The boundary's volume fractions / user scalars / species the tab's
    shared inputs reload (null: that input does not apply)."""
    from ..inputs import scalars, species, volume_fractions
    out = {}
    target = {'kind': 'boundary', 'bcid': int(bcid)}
    for key, mod in (('volume_fractions', volume_fractions), ('scalars', scalars), ('species', species)):
        got = None
        if key in load:
            try:
                got = mod.get(target)['values']
            except (NotApplicable, NotFound):
                got = None
        out[key] = got
    return out


# --------------------------------------------------------------------------- Initialize
def initialize_plan() -> dict:
    stale, notice = rules.out_of_date()
    workflow = rules.facade()
    return {'available': rules.initialize_available(workflow), 'question': rules.QUESTION_INITIALIZE,
            'out_of_date': {'stale': bool(stale), 'notice': notice}}


async def initialize() -> dict:
    workflow = rules.facade()
    if not rules.initialize_available(workflow):
        raise PreconditionFailed('Initialize is not available for this case (its physics family is not '
                                 'implemented far enough, or its case settings are refused)',
                                 reason='initialize_unavailable')
    try:
        await rules.initialize_case(workflow)
    except Exception as e:                                   # noqa: BLE001 - the dialog's closing text
        from foamflow.openfoam.solver import SolverNotFound
        from foamflow_core.exception import CanceledException
        reason = ('permission_error' if isinstance(e, PermissionError) else
                  'solver_not_found' if isinstance(e, SolverNotFound) else
                  'cancelled' if isinstance(e, CanceledException) else
                  'runtime_error' if isinstance(e, RuntimeError) else 'failed')
        raise ExecutionFailed(rules.initialize_finish_text(e), reason=reason, cause=e) from e
    return {'text': rules.initialize_finish_text(None)}


# --------------------------------------------------------------------------- sections
def section_delete(region: str, name: str) -> None:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    if region not in [r for r, _t in rules.tabs(db)]:
        raise NotFound(f'no region {region!r}', field='region')
    if name not in rules.section_names(db, region):
        raise NotFound(f'no section {name!r} in region {region!r}', field='name')
    rules.apply_in_command(db, rules.delete_section_steps(region, name))
    return None


def operations() -> list:
    pg, wg = SRC + 'initialization_page.InitializationPage', SRC + 'initialization_widget.'
    region = Param('region', 'string', description="the region's name ('' for a single-region case)")
    return [
        Operation('initialization.page.get', FAMILY, page_get, (), result='object', result_schema=_PAGE,
                  errors=('no_case', 'validation_failed'),
                  description='the Initialization page: the method and potential-flow options, the ABL step, '
                  'each region tab (boxes, seeds, additional and imported fields, Compute from, sections) and '
                  'whether Initialize is available', source=pg + '._load'),
        Operation('initialization.page.save', FAMILY, page_save_all, (
            Param('potential_flow', 'object', required=False, default=None, nullable=True,
                  description='{hybrid, non_orthogonal_correctors (0-100), write_phi, initialise_ubcs, write_p, '
                  'patches: {patch: "" | "fixedValue" | "zeroGradient"}}; keys left out keep what is stored'),
            Param('atm_boundary_layer', 'object', required=False, default=None, nullable=True,
                  description='{enabled, outlet_patches (space separated)}'),
            Param('regions', 'object', required=False, default=None, nullable=True,
                  description='{region: {values: {x_velocity, y_velocity, z_velocity, pressure, temperature, '
                  'scale_of_velocity, turbulent_intensity, turbulent_viscosity_ratio, intermittency, '
                  'momentum_thickness_re, reynolds_stress}, seeds: {k, epsilon, omega, nuTilda, nut} '
                  '(blank: derive), scalar_fields: {name: value} (the whole table), vector_fields: '
                  '{name: [x, y, z]} (multiphaseEuler only)}}; texts as typed in the boxes; ' + _EXTRA_DOC)),
                  result='object', result_schema=_PAGE,
                  errors=('validation_failed', 'not_applicable', 'not_found', 'busy', 'no_case', 'persistence_failed'), writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  description="the page's save: checks in the page's order and texts, then the region initial "
                  'values and every block in one transaction; returns the page after it', source=pg + '.save'),
        Operation('initialization.imported_fields.set', FAMILY, imported_fields_set, (
            region,
            Param('source_directory', 'string', required=False, default='', kind='path',
                  description='a time folder of a solution; relative: to the case'),
            Param('fields', 'string', required=False, default='', description='space-separated field names')),
                  result='object', result_schema={'type': 'object', 'additionalProperties': False, 'properties': {
                      'source_directory': {'type': 'string'}, 'fields': {'type': 'string'}}},
                  errors=('validation_failed', 'not_found', 'busy', 'no_case', 'persistence_failed'), writes=True, transaction='command',
                  refused_while_solver_runs=True, paths_declared=True,
                  description='the Imported Fields group of one region (the folder and fields are probed '
                  'first, as the page does before its save)', source=wg + 'ImportedFieldsWidget.appendToWriter'),
        Operation('initialization.map_fields.get', FAMILY, map_fields_get, (region,),
                  result='object', result_schema=_MAP, errors=('not_found', 'no_case', 'validation_failed'),
                  description='the Map Fields group ("Initialize From Previous Case") of one region as the tab '
                  'shows it', source=wg + 'MapFieldsWidget.load'),
        Operation('initialization.map_fields.set', FAMILY, map_fields_set, (
            region,
            Param('enabled', 'boolean', required=False, default=None, nullable=True,
                  description='the group is checked'),
            Param('source_case', 'string', required=False, default=None, nullable=True, kind='path',
                  description='the case folder to map from (relative: to this case); it must hold system/'),
            Param('source_time', 'string', required=False, default=None, nullable=True,
                  description='a time of the source case, or latestTime (empty: latestTime)'),
            Param('consistent', 'boolean', required=False, default=None, nullable=True,
                  description='Consistent (same geometry and patches)'),
            Param('map_lagrangian', 'boolean', required=False, default=None, nullable=True,
                  description='Map Lagrangian particles')),
                  result='object', result_schema=_MAP, errors=('validation_failed', 'not_found', 'busy', 'no_case', 'persistence_failed'), writes=True,
                  transaction='command', refused_while_solver_runs=True, paths_declared=True,
                  description='the Map Fields group of one region and the page save (values left out keep what '
                  'the group shows; the source case is probed as the page probes it before its save)',
                  source=wg + 'MapFieldsWidget.appendToWriter'),
        Operation('initialization.compute_from_boundary', FAMILY, compute_from_boundary, (
            region, Param('boundary', 'string', description='a velocityInlet or freeStream '
                          'boundary of the region'),
            Param('values', 'object', required=False, default=None, nullable=True,
                  description='box texts to compute with instead of the stored ones (the velocity scale, '
                  'pressure and temperature are read)')),
                  result='object', result_schema={'type': 'object', 'additionalProperties': False, 'properties': {
                      'region': {'type': 'string'}, 'boundary': {'type': 'string'},
                      'values': _STR_MAP, 'refused': {'type': 'string'},
                      'volume_fractions': {'type': ['object', 'null']}, 'scalars': {'type': ['object', 'null']},
                      'species': {'type': ['object', 'null']}}},
                  errors=('validation_failed', 'not_applicable', 'not_found', 'precondition_failed', 'no_case'),
                  description='"Compute from": the box texts it fills (nothing is written) and the shared '
                  'inputs the boundary gives', source=wg + 'InitializationWidget._computeFromBoundary'),
        Operation('initialization.initialize.plan', FAMILY, initialize_plan, (), errors=('no_case', 'validation_failed'), result='object',
                  result_schema={'type': 'object', 'additionalProperties': False, 'properties': {
                      'available': {'type': 'boolean'}, 'question': {'type': 'string'},
                      'out_of_date': {'type': 'object', 'additionalProperties': False, 'properties': {
                          'stale': {'type': 'boolean'}, 'notice': {'type': 'string'}}}}},
                  description='what Initialize will do: whether it is available, the question the page asks',
                  source=pg + '._updateEnabled'),
        Operation('initialization.initialize', FAMILY, initialize, (), result='object',
                  result_schema={'type': 'object', 'additionalProperties': False, 'properties': {
                      'text': {'type': 'string'}}},
                  errors=('precondition_failed', 'execution_failed', 'busy', 'confirm_required', 'no_case', 'validation_failed'), writes=True, transaction='layer',
                  destructive=True, plan_op='initialization.initialize.plan', long_running=True,
                  refused_while_solver_runs=True,
                  description='Initialize (after a save): the case is written and the initialisation '
                  'utilities run; every saved result is deleted. A failure carries the closing text '
                  '(details.reason: permission_error, solver_not_found, cancelled, runtime_error, failed)',
                  source=pg + '._initialize'),
        Operation('initialization.section.delete', FAMILY, section_delete,
                  (region, Param('name', 'string', description='the section name')),
                  result='null', errors=('not_found', 'busy', 'confirm_required', 'no_case', 'persistence_failed', 'validation_failed'), writes=True, transaction='command', destructive=True,
                  plan_op='initialization.page.get', refused_while_solver_runs=True,
                  description='Delete of the section list', source=wg + 'InitializationWidget._deleteOption'),
        live('initialization.section.display', 'initialization_sections', 'display',
             (region, Param('name', 'string', description='the section name'),
              Param('visible', 'boolean', required=False, default=True,
                    description='true shows the section in the viewport, false hides it')),
             errors=('not_found',), check=_display_kwargs,
             description="a section's eye: show or hide it in the viewport (refused with no_mesh for a cell "
             'zone while no mesh is loaded)', source=wg + 'SectionRow.onClicked'),
    ]


# --------------------------------------------------------------------------- R-SOL: the whole page in one save
# One code path (2026-11-18): the page's save calls initialization.page.save with everything a
# region tab shows, so the shared inputs, Imported Fields and Map Fields of each region are
# written in the same transaction as the values (the page used to queue them on its own writer).
# A section stored with no name gets its default name here (GG-155), not while the page loads.
_REGION_EXTRA = ('imported_fields', 'map_fields', 'volume_fractions', 'scalars', 'species')
_EXTRA_DOC = ('per region also imported_fields {source_directory, fields}, map_fields {enabled, source_case, '
              'source_time, consistent, map_lagrangian}, volume_fractions {material id: fraction}, scalars '
              '{scalar id: value}, species {specie id: ratio} (the shared inputs of the region tab)')


def _save_region_extras(region: str, given: dict) -> None:
    from ..inputs import scalars, species, volume_fractions
    target = {'kind': 'initial_values', 'region': region}
    for key, mod in (('volume_fractions', volume_fractions), ('scalars', scalars), ('species', species)):
        if key in given:
            values = given[key]
            if not isinstance(values, dict):
                raise ValidationFailed(errors=[FieldError(f'regions.{region}.{key}', 'wrong_type',
                                                          '{id: value} is expected')])
            mod.set_(target, values)
    if 'imported_fields' in given:
        imp = given['imported_fields'] or {}
        errors = _unknown(imp, ('source_directory', 'fields'), f'regions.{region}.imported_fields')
        if errors:
            raise ValidationFailed(errors=errors)
        imported_fields_set(region, _text(imp.get('source_directory', ''), 'source_directory'),
                            _text(imp.get('fields', ''), 'fields'))
    if 'map_fields' in given:
        mf = given['map_fields'] or {}
        errors = _unknown(mf, _MAP['properties'], f'regions.{region}.map_fields')
        if errors:
            raise ValidationFailed(errors=errors)
        map_fields_set(region, **{k: v for k, v in mf.items() if k != 'region'})


def name_nameless_sections() -> None:
    """GG-155: every section stored with no name (or 'None') gets its default name."""
    from foamflow.coredb import coredb
    from foamflow.coredb.initialization_db import InitializationDB
    db = coredb.CoreDB()
    for r, _t in rules.tabs(db):
        names = rules.section_names(db, r)
        if any(not (n or '').strip() or n == 'None' for n in names):
            InitializationDB.nameNamelessSections(db, r)


def page_save_all(potential_flow=None, atm_boundary_layer=None, regions=None) -> dict:
    """``initialization.page.save``: the shared inputs, Imported Fields and Map Fields of each
    region first, then the page's own values (``page_save``), all in the command's transaction."""
    if isinstance(regions, dict):
        from foamflow.coredb import coredb
        names = [r for r, _t in rules.tabs(coredb.CoreDB())]
        rest = {}
        for r, given in regions.items():
            if isinstance(given, dict) and r in names:
                _save_region_extras(r, {k: given[k] for k in _REGION_EXTRA if k in given})
                given = {k: v for k, v in given.items() if k not in _REGION_EXTRA}
            rest[r] = given
        regions = rest
    name_nameless_sections()
    return page_save(potential_flow, atm_boundary_layer, regions)
