# -*- coding: utf-8 -*-
"""Operations of the initialization section dialog
(``solution/initialization/section_dialog.py``, work package S4-3; opened by
Create / Edit and a double-click of the Initialization tab's section list).
The rules are ``section_rules.py``; the dialog calls the same functions.

* ``initialization.section.get``: what the edit page shows for a stored
  section, or (no name) what the create page starts a new one with; and what
  the dialog offers in that region (``offered``).
* ``initialization.section.create``: the create page (name, type) and OK.
* ``initialization.section.edit``: the edit page and OK (values left out keep
  what is stored; the name and type do not change).

Both check in the dialog's order with its texts (``validation_failed``; a
taken name is ``conflict``; the Cell Zone type in a region without zones is
``precondition_failed``/``no_cell_zone``) and write the section, its volume
fractions, user scalars, species and additional scalar fields in one
transaction. A value the dialog hides here (velocity / pressure on a solid
region, temperature without energy, a group the region does not have, a
geometry box of another type) is ``not_applicable``.
"""
from __future__ import annotations

from ..errors import Conflict, FieldError, NotApplicable, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import page_rules, section_rules as rules

FAMILY = 'initialization'
SRC = 'view.solution.initialization.section_dialog.SectionDialog'

_TEXT = {'type': 'string'}
_VEC = {'type': 'array', 'items': _TEXT, 'minItems': 3, 'maxItems': 3}
_STR_MAP = {'type': 'object', 'additionalProperties': _TEXT}
_ON_VALUE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'enabled': {'type': 'boolean'}, 'value': _TEXT}}
_ON_VALUES = {'type': ['object', 'null'], 'additionalProperties': False, 'properties': {
    'enabled': {'type': 'boolean'}, 'values': _STR_MAP}}
_OFFERED = {'type': 'object', 'additionalProperties': False, 'properties': {
    'velocity': {'type': 'boolean'}, 'pressure': {'type': 'boolean'}, 'temperature': {'type': 'boolean'},
    'volume_fractions': {'type': ['object', 'null'], 'additionalProperties': _TEXT,
                         'description': '{material id: name}; null: not offered'},
    'scalars': {'type': ['object', 'null'], 'additionalProperties': _TEXT,
                'description': '{scalar id: field name}; null: none'},
    'species': {'type': ['object', 'null'], 'additionalProperties': False, 'properties': {
        'mixture': _TEXT, 'name': _TEXT, 'species': _STR_MAP}},
    'scalar_fields': {'type': 'boolean'},
    'vector_fields': {'type': 'boolean'},
    'cell_zones': {'type': 'array', 'items': _TEXT}}}
_SECTION = {'type': 'object', 'additionalProperties': False, 'properties': {
    'region': _TEXT, 'name': {'type': ['string', 'null']},
    'type': {'type': ['string', 'null'], 'enum': list(rules.TYPES) + [None]},
    'point1': {'type': ['array', 'null'], 'items': _TEXT}, 'point2': {'type': ['array', 'null'], 'items': _TEXT},
    'radius': {'type': ['string', 'null']}, 'cell_zone': {'type': ['string', 'null']},
    'override_boundary_value': {'type': 'boolean'}, 'face_only': {'type': 'boolean'},
    'velocity': {'type': 'object', 'additionalProperties': False, 'properties': {
        'enabled': {'type': 'boolean'}, 'value': _VEC}},
    'pressure': _ON_VALUE, 'temperature': _ON_VALUE,
    'volume_fractions': _ON_VALUES,
    'scalars': {'type': ['object', 'null'], 'additionalProperties': _ON_VALUE},
    'species': _ON_VALUES,
    'scalar_fields': {'type': ['object', 'null'], 'additionalProperties': _TEXT},
    'vector_fields': {'type': ['object', 'null'], 'additionalProperties': _VEC},
    'offered': _OFFERED}}

GEOMETRY_KEYS = ('point1', 'point2', 'radius')


# --------------------------------------------------------------------------- reads
def _region(db, region):
    if region not in [r for r, _t in page_rules.tabs(db)]:
        raise NotFound(f'no region {region!r}', field='region')


def offered(db, rname) -> dict:
    """What the dialog shows in ``rname`` (the widgets' own conditions)."""
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    fluid = rules.fluid(rname)
    out = {'velocity': fluid, 'pressure': fluid, 'temperature': rules.temperature_shown(rname),
           'volume_fractions': None, 'scalars': None, 'species': None, 'scalar_fields': fluid,
           # FF-0368: the additional vector table, where the region's is offered (FA-RG2-10)
           'vector_fields': bool(fluid and page_rules.vector_fields_shown(rname=rname)),
           'cell_zones': [n for _i, n in rules.cell_zones(rname, db)]}
    if fluid:
        if ModelsDB.anyMultiphaseRegion():
            out['volume_fractions'] = {str(m): MaterialDB.getName(m) for m in RegionDB.getSecondaryMaterials(rname)}
        scalars = rules.user_scalars(rname, db)
        if scalars:
            out['scalars'] = {str(i): n for i, n in scalars}
        mid = RegionDB.getMaterial(rname)
        if MaterialDB.getType(mid) == MaterialType.MIXTURE:
            out['species'] = {'mixture': str(mid), 'name': MaterialDB.getName(mid),
                              'species': {str(s): n for s, n in MaterialDB.getSpecies(mid).items()}}
    return out


def _new(rname, offer) -> dict:
    """What the create page starts a new section with (empty boxes)."""
    return {'region': rname, 'name': None, 'type': None, 'point1': None, 'point2': None, 'radius': None,
            'cell_zone': None, 'override_boundary_value': False, 'face_only': False,
            'velocity': {'enabled': False, 'value': ['', '', '']},
            'pressure': {'enabled': False, 'value': ''}, 'temperature': {'enabled': False, 'value': ''},
            'volume_fractions': None if offer['volume_fractions'] is None else {
                'enabled': False, 'values': {m: '0' for m in offer['volume_fractions']}},
            'scalars': None if offer['scalars'] is None else {
                s: {'enabled': False, 'value': ''} for s in offer['scalars']},
            'species': None if offer['species'] is None else {
                'enabled': False, 'values': {s: '' for s in offer['species']['species']}},
            'scalar_fields': {} if offer['scalar_fields'] else None,
            'vector_fields': {} if offer['vector_fields'] else None,
            'offered': offer}


def _stored(db, rname, name, offer) -> dict:
    from foamflow.coredb.initialization_db import InitializationDB
    from ..inputs import species, volume_fractions
    path = rules.section_xpath(rname, name)
    scalar_ids = list(offer['scalars'] or ())
    s = rules.read(rname, name, [int(i) for i in scalar_ids], db=db)
    zones = dict(rules.cell_zones(rname, db))
    out = {'region': rname, 'name': name, 'type': s['type'], 'point1': s.get('point1'), 'point2': s.get('point2'),
           'radius': s.get('radius'), 'cell_zone': zones.get(s.get('cell_zone')),
           'override_boundary_value': s['override_boundary_value'], 'face_only': s['face_only'],
           'velocity': {'enabled': s['velocity'][0], 'value': s['velocity'][1]},
           'pressure': {'enabled': s['pressure'][0], 'value': s['pressure'][1]},
           'temperature': {'enabled': s['temperature'][0], 'value': s['temperature'][1]},
           'volume_fractions': None, 'scalars': None, 'species': None, 'scalar_fields': None,
           'vector_fields': None, 'offered': offer}
    if offer['volume_fractions'] is not None:
        out['volume_fractions'] = {'enabled': s['volume_fractions'], 'values': volume_fractions.read(
            db, path + volume_fractions.SUBPATH, list(offer['volume_fractions']))}
    if offer['scalars'] is not None:
        out['scalars'] = {str(i): {'enabled': on, 'value': v} for i, (on, v) in s['scalars'].items()}
    if offer['species'] is not None:
        sp = offer['species']
        shown = species.read(db, path + species.SUBPATH, sp['mixture'], list(sp['species']), True)
        out['species'] = {'enabled': shown['on'], 'values': shown['values']}
    if offer['scalar_fields']:
        out['scalar_fields'] = dict(InitializationDB.getScalarFields(rname, name, db=db))
    if offer['vector_fields']:
        out['vector_fields'] = {k: [repr(c) for c in v]
                                for k, v in InitializationDB.getVectorFields(rname, name, db=db).items()}
    return out


def section_get(region: str, name=None) -> dict:
    from ..transaction import require_case
    db = require_case()
    _region(db, region)
    offer = offered(db, region)
    if name is None:
        return _new(region, offer)
    if name not in page_rules.section_names(db, region):
        raise NotFound(f'no section {name!r} in region {region!r}', field='name')
    return _stored(db, region, name, offer)


# --------------------------------------------------------------------------- the save
def _text(value, field) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValidationFailed(errors=[FieldError(field, 'wrong_type', 'a number or its text is expected')])
    return value if isinstance(value, str) else str(value)


def _vec(value, field) -> list:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValidationFailed(errors=[FieldError(field, 'wrong_type', '[x, y, z] is expected')])
    return [_text(v, f'{field}.{i}') for i, v in enumerate(value)]


def _obj(value, field) -> dict:
    if not isinstance(value, dict):
        raise ValidationFailed(errors=[FieldError(field, 'wrong_type', 'an object is expected')])
    return value


def _unknown(given: dict, allowed, base) -> None:
    bad = [k for k in given if k not in allowed]
    if bad:
        raise ValidationFailed(errors=[FieldError(f'{base}.{k}', 'unknown_field', f'{k!r} is not known here')
                                       for k in bad])


def _hidden(field, why):
    # API_CONVENTIONS 4.3: refused per field (validation_failed, field code not_applicable)
    raise ValidationFailed(errors=[FieldError(field, 'not_applicable', f'{field}: {why}')])


def _merge_on(state: dict, given, field, vector=False) -> None:
    given = _obj(given, field)
    _unknown(given, ('enabled', 'value'), field)
    state['enabled'] = bool(given.get('enabled', True))
    if 'value' in given:
        state['value'] = _vec(given['value'], field + '.value') if vector else _text(given['value'],
                                                                                       field + '.value')


def _merge_values(state: dict, given, field, keys, value_key='values') -> None:
    given = _obj(given, field)
    _unknown(given, ('enabled', value_key), field)
    if 'enabled' in given:
        state['enabled'] = bool(given['enabled'])
    elif value_key in given:
        state['enabled'] = True
    if value_key in given:
        values = _obj(given[value_key], f'{field}.{value_key}')
        values = {str(k): v for k, v in values.items()}
        _unknown(values, keys, f'{field}.{value_key}')
        for k, v in values.items():
            state[value_key][k] = _text(v, f'{field}.{value_key}.{k}')


def _merge(state: dict, kind, given: dict, create: bool, face_only_stored: bool) -> dict:
    offer = state['offered']
    labels = rules.GEOMETRY_LABELS[kind]
    for key in GEOMETRY_KEYS:
        if given.get(key) is None:
            continue
        if key not in labels:
            _hidden(key, f'a {kind} section has no {key}')
        state[key] = _vec(given[key], key) if key != 'radius' else _text(given[key], key)
    if create:
        for key in labels:
            if state.get(key) is None:
                state[key] = ['', '', ''] if key != 'radius' else ''
    if given.get('cell_zone') is not None:
        if kind != 'cellZone':
            _hidden('cell_zone', f'a {kind} section has no cell zone')
        if given['cell_zone'] not in offer['cell_zones']:
            raise NotFound(f'no cell zone {given["cell_zone"]!r} in the region', field='cell_zone')
        state['cell_zone'] = given['cell_zone']
    for key in ('override_boundary_value', 'face_only'):
        if given.get(key) is not None:
            if not isinstance(given[key], bool):
                raise ValidationFailed(errors=[FieldError(key, 'wrong_type', 'true or false is expected')])
            state[key] = given[key]
    # FF-0369: a section without a stored faceOnly leaf (older than schema v65) gets the leaf
    # when the box is ticked (section_rules.flag_steps), so face_only is no longer refused there.
    for key, vector in (('velocity', True), ('pressure', False), ('temperature', False)):
        if given.get(key) is None:
            continue
        if not offer[key]:
            _hidden(key, 'not shown for this region (a solid region has no velocity or pressure; temperature '
                         'needs the energy model)')
        _merge_on(state[key], given[key], key, vector)
    for key, keys in (('volume_fractions', offer['volume_fractions']),
                      ('species', (offer['species'] or {}).get('species'))):
        if given.get(key) is None:
            continue
        if keys is None:
            _hidden(key, 'the region has no such group')
        _merge_values(state[key], given[key], key, list(keys))
    if given.get('scalars') is not None:
        if offer['scalars'] is None:
            _hidden('scalars', 'the region has no user-defined scalar')
        scalars = {str(k): v for k, v in _obj(given['scalars'], 'scalars').items()}
        _unknown(scalars, list(offer['scalars']), 'scalars')
        for sid, v in scalars.items():
            _merge_on(state['scalars'][sid], v, f'scalars.{sid}')
    if given.get('scalar_fields') is not None:
        if not offer['scalar_fields']:
            _hidden('scalar_fields', 'a solid region has no additional fields')
        fields = _obj(given['scalar_fields'], 'scalar_fields')
        state['scalar_fields'] = {str(k).strip(): _text(v, f'scalar_fields.{k}').strip()
                                  for k, v in fields.items() if str(k).strip()}
    if given.get('vector_fields') is not None:
        # FF-0368: the section's own additional vector table (the whole table, as scalar_fields)
        if not offer['vector_fields']:
            _hidden('vector_fields', 'the additional vector fields are offered only with the multiphaseEuler '
                                     'solver, in a fluid region')
        fields = _obj(given['vector_fields'], 'vector_fields')
        state['vector_fields'] = {str(k).strip(): [t.strip() for t in _vec(v, f'vector_fields.{k}')]
                                  for k, v in fields.items() if str(k).strip()}
    return state


def _number_code(text) -> str:
    """not_a_number for text that is not a finite number, else out_of_range."""
    import math
    try:
        return 'out_of_range' if math.isfinite(float(str(text).strip())) else 'not_a_number'
    except ValueError:
        return 'not_a_number'


def _refused_code(field, state) -> str:
    """The field code of a section_rules refusal: the quantities refuse only
    text that is not a number; the geometry refuses that or a bad shape."""
    if field in ('velocity', 'pressure', 'temperature'):
        return 'not_a_number'
    if field == 'geometry':
        texts = [t for k in ('point1', 'point2') for t in (state.get(k) or ())] +             ([state['radius']] if state.get('radius') is not None else [])
        return 'not_a_number' if 'not_a_number' in {_number_code(t) for t in texts} else 'out_of_range'
    return 'schema_refused'


def _refuse(field, text, code='schema_refused'):
    raise ValidationFailed(errors=[FieldError(field, code, text)])


def _check_inputs(state) -> None:
    """The widgets' own checks, in the dialog's order."""
    from foamflow_core.pfloat import PFloat
    from ..inputs import volume_fractions
    offer = state['offered']
    vf = state['volume_fractions']
    if vf is not None and vf['enabled']:
        for mid, text in vf['values'].items():
            if _number_code(text) == 'not_a_number':
                # FF-0303: the dialog's widget refuses it with the same text (nan / inf too)
                _refuse(f'volume_fractions.values.{mid}',
                        f'Volume fraction of {offer["volume_fractions"][mid]} must be a number', 'not_a_number')
        broken = volume_fractions.refusal(vf['values'])
        if broken:
            _refuse('volume_fractions.values' + (f'.{broken["mid"]}' if broken['mid'] else ''),
                    volume_fractions.MESSAGES[broken['code']],
                    'not_a_number' if broken['code'] == 'not_a_number' else 'out_of_range')
    for sid, row in (state['scalars'] or {}).items():
        if row['enabled']:
            try:
                PFloat(row['value'], offer['scalars'][sid])
            except ValueError as e:
                _refuse(f'scalars.{sid}', str(e), _number_code(row['value']))
    sp = state['species']
    if sp is not None and sp['enabled']:
        total = 0
        for smid, sname in offer['species']['species'].items():
            try:
                total += float(PFloat(sp['values'][smid], 'Species ' + sname))
            except ValueError as e:
                _refuse(f'species.values.{smid}', str(e), _number_code(sp['values'][smid]))
        if total == 0:
            _refuse('species.values', 'The sum of the composition ratios of the mixture "{}" is 0.'.format(
                offer['species']['name']), 'out_of_range')


def _save(db, region, name, kind, state, create: bool) -> None:
    from ..inputs import species, volume_fractions
    offer = state['offered']
    _check_inputs(state)
    zones = {n: i for i, n in rules.cell_zones(region, db)}
    sp_offer = offer['species']
    try:
        steps, configured = rules.head_steps(
            region, name, create, kind, {k: state[k] for k in GEOMETRY_KEYS if state.get(k) is not None},
            zones.get(state['cell_zone']), state['override_boundary_value'], state['face_only'],
            state['velocity']['value'] if state['velocity']['enabled'] else None,
            state['pressure']['value'] if state['pressure']['enabled'] else None,
            state['temperature']['value'] if state['temperature']['enabled'] else None,
            sp_offer['mixture'] if sp_offer else None, list(sp_offer['species']) if sp_offer else (), db=db)
    except rules.Refused as e:
        _refuse(e.field, str(e), _refused_code(e.field, state))
    path = rules.section_xpath(region, name)
    vf = state['volume_fractions']
    if vf is not None:
        xpath = path + volume_fractions.SUBPATH
        steps.append(rules.enabled_step(xpath, vf['enabled']))
        if vf['enabled']:
            rows = [{'mid': m, 'label': offer['volume_fractions'][m], 'text': vf['values'][m]}
                    for m in offer['volume_fractions']]
            steps += volume_fractions.plan(xpath, rows, {m: volume_fractions.stored_fraction(db, xpath, m)
                                                          for m in offer['volume_fractions']})
            configured = True
    if state['scalars'] is not None:
        values = {int(s): (r['value'] if r['enabled'] else None) for s, r in state['scalars'].items()}
        more, scalar_configured = rules.scalar_steps(path, create, values,
                                                     {int(s): offer['scalars'][s] for s in state['scalars']})
        steps += more
        configured = configured or scalar_configured
    now = []
    sp = state['species']
    if sp is not None:
        xpath = path + species.SUBPATH
        stored = species.stored_state(db, xpath, sp_offer['mixture'])
        context = {'on': True, 'optional': True, 'checked': sp['enabled'], 'mid': sp_offer['mixture'],
                   'mixture_name': sp_offer['name'], 'species': list(sp_offer['species'].items())}
        plan = species.plan(xpath, context, stored, sp['values'])
        if not plan['ok']:
            r = plan['refusal']
            _refuse('species.values', f'{r["name"]} must be a float' if r['code'] == 'not_a_number' else
                    f'The sum of the composition ratios of the mixture "{r["name"]}" is 0.',
                    'not_a_number' if r['code'] == 'not_a_number' else 'out_of_range')
        now, steps = plan['now'], steps + plan['steps']
        configured = configured or sp['enabled']
    if state['scalar_fields'] is not None or state.get('vector_fields') is not None:
        vectors = state.get('vector_fields') or {}
        msg = page_rules.check_additional_fields(state['scalar_fields'] or {}, vectors)
        if msg:
            _refuse('vector_fields' if msg.startswith('Additional vector') else 'scalar_fields', msg)
        had = bool(state.get('_had_scalar_fields'))
        had_vectors = bool(state.get('_had_vector_fields'))
        steps += page_rules.additional_fields_steps(region, name, state['scalar_fields'] or {}, vectors, had,
                                                    had_vectors)
        configured = configured or bool(state['scalar_fields']) or bool(vectors)
    if not configured:
        names = [rules.TITLES[k] for k in ('velocity', 'volume_fractions')
                 if (offer[k] if k == 'velocity' else offer[k] is not None) and not state[k]['enabled']]
        if sp is not None and not sp['enabled']:
            names.append(sp_offer['name'])
        names += [rules.TITLES[k] for k in ('pressure', 'temperature') if offer[k] and not state[k]['enabled']]
        _refuse('', rules.nothing_text(names), 'empty')
    page_rules.apply_in_command(db, now + steps)


def _db():
    from foamflow.coredb import coredb
    return coredb.CoreDB()


def section_create(region: str, type: str, name=None, **given) -> dict:          # noqa: A002 - the dialog's word
    db = _db()
    _region(db, region)
    if type not in rules.TYPES:
        raise ValidationFailed(errors=[FieldError('type', 'not_a_choice', f'type is one of {list(rules.TYPES)}')])
    if name is None:
        name = rules.unique_name(region, db)       # GG-155
    else:
        if rules.name_refusal(name):
            _refuse('name', rules.NAME_REFUSAL)
        if rules.name_taken(region, name, db):
            raise Conflict(rules.NAME_TAKEN, field='name', reason='duplicate_name', name=name)
    offer = offered(db, region)
    if type == 'cellZone' and not offer['cell_zones']:
        raise PreconditionFailed(rules.NO_CELL_ZONE, reason='no_cell_zone')
    state = _new(region, offer)
    if type == 'cellZone':
        state['cell_zone'] = offer['cell_zones'][0]             # the first zone is chosen
    state = _merge(state, type, given, True, True)
    _save(db, region, name, type, state, True)
    return _stored(db, region, name, offer)


def section_edit(region: str, name: str, **given) -> dict:
    db = _db()
    _region(db, region)
    if name not in page_rules.section_names(db, region):
        raise NotFound(f'no section {name!r} in region {region!r}', field='name')
    offer = offered(db, region)
    state = _stored(db, region, name, offer)
    state['_had_scalar_fields'] = bool(state['scalar_fields'])
    state['_had_vector_fields'] = bool(state['vector_fields'])
    face_stored = bool(db.exists(rules.section_xpath(region, name) + '/faceOnly'))
    state = _merge(state, state['type'], given, False, face_stored)
    _save(db, region, name, state['type'], state, False)
    return _stored(db, region, name, offer)


def _value_params() -> tuple:
    vec = 'texts as typed in the boxes (numbers are accepted)'
    return (
        Param('point1', 'array', required=False, default=None, nullable=True,
              description=f'[x, y, z]: Min (hex), Axis Point 1 (cylinder), Center (sphere); {vec}'),
        Param('point2', 'array', required=False, default=None, nullable=True,
              description='[x, y, z]: Max (hex), Axis Point 2 (cylinder)'),
        Param('radius', 'any', required=False, default=None, nullable=True,
              schema={'oneOf': [{'type': 'number'}, {'type': 'string'}, {'type': 'null'}]},
              description='cylinder or sphere radius: a number or its text as typed'),
        Param('cell_zone', 'string', required=False, default=None, nullable=True,
              description='Cell Zone type: the zone name (create: the first zone when left out)'),
        Param('override_boundary_value', 'boolean', required=False, default=None, nullable=True,
              description='Override Boundary Value: the section also sets the boundary faces it touches'),
        Param('face_only', 'boolean', required=False, default=None, nullable=True,
              description='Boundary Faces Only'),
        Param('velocity', 'object', required=False, default=None, nullable=True,
              description='{enabled (default true), value: [x, y, z]}; fluid regions only'),
        Param('pressure', 'object', required=False, default=None, nullable=True,
              description='{enabled (default true), value}; fluid regions only'),
        Param('temperature', 'object', required=False, default=None, nullable=True,
              description='{enabled (default true), value}; needs the energy model in a fluid region'),
        Param('volume_fractions', 'object', required=False, default=None, nullable=True,
              description='{enabled, values: {material id: fraction}}'),
        Param('scalars', 'object', required=False, default=None, nullable=True,
              description='{scalar id: {enabled (default true), value}} (user-defined scalars)'),
        Param('species', 'object', required=False, default=None, nullable=True,
              description='{enabled, values: {specie id: ratio}} (a mixture region)'),
        Param('scalar_fields', 'object', required=False, default=None, nullable=True,
              description='{field name: value}: the whole Additional Fields scalar table'),
        Param('vector_fields', 'object', required=False, default=None, nullable=True,
              description='{field name: [x, y, z]}: the whole Additional Fields vector table (offered with '
                          'multiphaseEuler; written to setFieldsDict as volVectorFieldValue)'),
    )


def operations() -> list:
    region = Param('region', 'string', description="the region's name ('' for a single-region case)")
    errors = ('validation_failed', 'not_applicable', 'not_found', 'conflict', 'precondition_failed')
    return [
        Operation('initialization.section.get', FAMILY, section_get, (
            region, Param('name', 'string', required=False, default=None, nullable=True,
                          description='the section; null: what a new section starts with')),
                  result='object', result_schema=_SECTION, errors=('not_found', 'no_case', 'validation_failed'),
                  description='an initialization section as the edit page shows it (or a new one as the create '
                  'page starts it) and what the dialog offers in the region', source=SRC + '._load'),
        Operation('initialization.section.create', FAMILY, section_create, (
            region, Param('type', 'string', choices=rules.TYPES, description='hex, cylinder, sphere or cellZone'),
            Param('name', 'string', required=False, default=None, nullable=True,
                  description='letters, numbers and underscores; null: the first free sectionN'),
        ) + _value_params(),
                  result='object', result_schema=_SECTION, errors=('validation_failed', 'not_applicable', 'not_found', 'conflict', 'precondition_failed', 'busy', 'no_case', 'persistence_failed'), writes=True, transaction='command',
                  refused_while_solver_runs=True,
                  description="the section dialog's create page and OK: checks in the dialog's order and texts "
                  '(at least one parameter configured), then the section in one transaction',
                  source=SRC + '._accept'),
        Operation('initialization.section.edit', FAMILY, section_edit, (
            region, Param('name', 'string', description='the section'),
        ) + _value_params(),
                  result='object', result_schema=_SECTION, errors=('validation_failed', 'not_applicable', 'not_found', 'conflict', 'precondition_failed', 'busy', 'no_case', 'persistence_failed'), writes=True, transaction='command',
                  refused_while_solver_runs=True,
                  description="the section dialog's edit page and OK (values left out keep what is stored)",
                  source=SRC + '._accept'),
    ]


__all__ = ['offered', 'section_get', 'section_create', 'section_edit', 'operations']

# Control names: the section dialog's p1x p1y p1z are ``point1`` and p2x p2y p2z
# are ``point2``.
