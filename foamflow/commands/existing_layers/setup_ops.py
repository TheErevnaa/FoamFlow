# -*- coding: utf-8 -*-
"""Operations over the Setup options layer's own functions (P13).

``foamflow.services.setup_api.materials`` / ``radiation`` / ``rules`` are
plain functions the window and the case writers call; each operation here
calls one of them (``source`` names it, so the inventory row of that
function resolves) and returns its value. Where a function takes the open
store (``db``) the operation hands it the store; where it takes a material's
xpath the operation takes the material id and asks the layer for the xpath.

The two material writers run inside the command's transaction and first ask
the layer's own checker (``density_problems`` / ``thermo_properties_problems``);
a refusal is ``validation_failed`` and nothing is written.

The ``setup.boundary_expressions.*_binding`` operations take the binding as a
plain dict, build the layer's ``BoundaryBinding`` from it and call the
Setup options API method (``validate`` / ``plan`` / ``bind``).
"""
from __future__ import annotations

from ..errors import NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param

MAT = 'foamflow.services.setup_api.materials.'
RAD = 'foamflow.services.setup_api.radiation.'
RUL = 'foamflow.services.setup_api.rules.'
BCX = 'foamflow.services.setup_api.boundary_expressions.BoundaryExpressionsAPI.'

ERRORS = ('validation_failed', 'not_found', 'precondition_failed', 'no_case', 'persistence_failed',
          'internal_error')

MID = {'type': 'string', 'pattern': r'^[0-9]+$', 'description': 'a material id (mid) of the open project'}
REFUSAL = {'type': 'object', 'required': ['path', 'code', 'message'],
           'properties': {'path': {'type': 'string'}, 'code': {'type': 'string'}, 'message': {'type': 'string'}}}
REFUSALS = {'type': 'array', 'items': REFUSAL, 'description': 'every refusal; empty: the value is accepted'}
DENSITY_SPECS = ['constant', 'perfectGas', 'polynomial', 'rPolynomial', 'incompressiblePerfectGas',
                 'PengRobinsonGas', 'boussinesq', 'perfectFluid']
NUMBER_TEXT = {'oneOf': [{'type': 'number'}, {'type': 'string'}]}
DENSITY_VALUE = {
    'type': 'object', 'required': ['specification'],
    'description': 'a density specification and its coefficients (an omitted coefficient keeps the stored '
                   'value); polynomial and C are lists of numbers or one space-separated text',
    'properties': {'specification': {'type': 'string', 'enum': DENSITY_SPECS},
                   'constant': NUMBER_TEXT, 'rho0': NUMBER_TEXT, 'T0': NUMBER_TEXT, 'T': NUMBER_TEXT,
                   'beta': NUMBER_TEXT,
                   'polynomial': {'oneOf': [{'type': 'string'}, {'type': 'array', 'items': NUMBER_TEXT}]},
                   'C': {'oneOf': [{'type': 'string'}, {'type': 'array', 'items': NUMBER_TEXT}]}}}
DENSITY_READ = {'type': 'object', 'required': ['specification'],
                'description': 'the stored specification and its coefficients as stored text (null: absent)',
                'properties': {'specification': {'type': 'string'}}}
THERMO_PROPERTIES = {'type': 'string', 'enum': ['', 'liquid']}
THERMO_LEAVES = {'type': 'array', 'items': {'type': 'string', 'enum': ['type', 'energy']}}
CASE_STATE = {'type': 'object', 'required': ['compressible', 'energy', 'multiphase', 'multi_region',
                                             'density_based'],
              'properties': {k: {'type': 'boolean'} for k in ('compressible', 'energy', 'multiphase',
                                                              'multi_region', 'density_based')}}
RULE_REFUSAL = {'type': 'object', 'required': ['code', 'message'],
                'properties': {'code': {'type': 'string'}, 'message': {'type': 'string'},
                               'rule': {'type': 'string'}, 'subject': {'type': 'string'}}}
BOUNDARY_TYPES = {'type': 'array', 'items': {'type': 'string'}, 'description': 'BoundaryType values'}
BINDING = {'type': 'object', 'required': ['bcid', 'field'], 'additionalProperties': False,
           'description': 'what to bind: exactly one of text / expression_id / function_call',
           'properties': {'bcid': {'type': 'integer'}, 'field': {'type': 'string', 'minLength': 1},
                          'text': {'type': ['string', 'null']}, 'expression_id': {'type': ['string', 'null']},
                          'function_call': {'type': ['string', 'null']},
                          'declared_dims': {'type': ['string', 'null']}}}


def _p(name, schema, *, required=True, default=None, description=''):
    t = schema.get('type') if isinstance(schema, dict) else None
    jtype = t if isinstance(t, str) else ([x for x in t if x != 'null'][0] if isinstance(t, list) else 'any')
    nullable = isinstance(t, list) and 'null' in t
    return Param(name, jtype, required=required, default=default, nullable=nullable,
                 description=description or schema.get('description', ''), schema=schema)


def _op(op_id, fn, source, *, params=(), result='object', result_schema=None, description='', writes=False,
        destructive=False, needs_case=True, transaction='none', long_running=False):
    return Operation(id=op_id, family=op_id.rsplit('.', 1)[0], fn=fn, params=tuple(params), result=result,
                     result_schema=result_schema, errors=ERRORS, description=description, reads=True,
                     writes=writes, destructive=destructive, needs_case=needs_case,
                     refused_while_solver_runs=writes, long_running=long_running,
                     transaction=transaction, source=source, paths_declared=True)


def _db():
    from foamflow.coredb import coredb
    return coredb.CoreDB()


def _m():
    from foamflow.services.setup_api import materials
    return materials


def _r():
    from foamflow.services.setup_api import rules
    return rules


def _material(mid):
    """The id as the layer takes it; ``not_found`` when no such material."""
    mid = str(mid)
    if not _m().material_exists(_db(), mid):
        raise NotFound(f'no material {mid!r}', field='mid', reason='unknown_material')
    return mid


# ------------------------------------------------------------------ materials
def material_xpath(mid):
    return _m().xpath(_material(mid))


def material_exists(mid):
    return bool(_m().material_exists(_db(), str(mid)))


def offered_density_specs(mid):
    return list(_m().offered_density_specs(_db(), _material(mid)))


def read_density(mid):
    return _m().read_density(_db(), _material(mid))


def thermos_admitted(mid, density_spec):
    reason = _m().thermos_admitted(_db(), _material(mid), density_spec)
    return {'admitted': reason is None, 'reason': reason or ''}


def density_problems(mid, value):
    return list(_m().density_problems(_db(), _material(mid), value))


def write_density(mid, value):
    db, mid = _db(), _material(mid)
    problems = _m().density_problems(db, mid, value)
    if problems:
        raise ValidationFailed(errors=problems, operation='setup.materials.write_density')
    _m().write_density(db, mid, value)
    return _m().read_density(db, mid)


def clear_density_entry(mid, entry):
    db, mid = _db(), _material(mid)
    x = _m().xpath(mid)
    existed = bool(db.exists(f'{x}/density/{entry}'))
    _m().clear_density_entry(db, x, entry)
    return {'removed': existed}


def thermo_properties_offered(mid):
    offered, reason = _m().thermo_properties_offered(_db(), _material(mid))
    return {'offered': bool(offered), 'reason': reason}


def read_thermo_properties(mid):
    return _m().read_thermo_properties(_db(), _material(mid))


def thermo_properties_problems(mid, value):
    return list(_m().thermo_properties_problems(_db(), _material(mid), value))


def write_thermo_properties(mid, value):
    db, mid = _db(), _material(mid)
    problems = _m().thermo_properties_problems(db, mid, value)
    if problems:
        raise ValidationFailed(errors=problems, operation='setup.materials.write_thermo_properties')
    offered, reason = _m().thermo_properties_offered(db, mid)
    if not offered:   # the dialog hides the row and its save skips it
        raise PreconditionFailed(reason, reason='not_offered')
    _m().write_thermo_properties(db, mid, value)
    return _m().read_thermo_properties(db, mid)


def thermo_type_stored(mid):
    return _m().thermo_type_stored(_m().xpath(_material(mid)))


def drop_unchosen_thermo_type(mid, leaves, drop_empty_element=False):
    _m().drop_unchosen_thermo_type(_m().xpath(_material(mid)), list(leaves), bool(drop_empty_element))
    return _m().thermo_type_stored(_m().xpath(mid))


def derived_thermo_type(mid):
    return _m().derived_thermo_type(_material(mid))


# ------------------------------------------------------------------ radiation
def view_factor_patch_types():
    from foamflow.services.setup_api import radiation
    return sorted(getattr(t, 'value', t) for t in radiation.view_factor_patch_types())


def participating_patches(region):
    from foamflow.services.setup_api import radiation
    if region not in _db().getRegions():
        raise NotFound(f'no region {region!r}', field='region', reason='unknown_region')
    return [{'bcid': str(b), 'name': n, 'type': getattr(t, 'value', t)}
            for b, n, t in radiation.participating_patches(region)]


# ------------------------------------------------------------------ rules
def positive_absolute_temperature(kind, data):
    if kind not in ('piecewiseLinear', 'polynomial', 'spatial'):
        raise ValidationFailed(errors=[{'path': 'kind', 'code': 'not_a_choice',
                                        'message': f'unknown temperature kind {kind!r}'}])
    return _r().positive_absolute_temperature(kind, data)


def zero_polynomial(text):
    return bool(_r().zero_polynomial(text))


def first_refusal(refusals):
    return _r().first_refusal(refusals)


def free_stream_offered(compressible, multiphase, density_based):
    return bool(_r().free_stream_offered(compressible=compressible, multiphase=multiphase,
                                         density_based=density_based))


def offered_boundary_types(compressible, energy, multiphase, multi_region, density_based, module=None):
    return list(_r().offered_boundary_types(compressible=compressible, energy=energy, multiphase=multiphase,
                                            multi_region=multi_region, density_based=density_based, module=module))


def case_state():
    return _r().case_state()


def free_stream_offered_now():
    return bool(_r().free_stream_offered_now())


def free_stream_refusal():
    return _r().free_stream_refusal()


def offered_boundary_types_now():
    return list(_r().offered_boundary_types_now())


def wave_offered_now():
    return bool(_r().wave_offered_now())


def generation_refusals():
    return list(_r().generation_refusals())


def refuse_free_stream_type(boundary_type):
    rules = _r()
    try:
        rules.refuse_free_stream_type(boundary_type)
    except rules.SetupRuleRefusal as exc:
        raise PreconditionFailed(str(exc), reason='not_offered', refusals=list(exc.refusals)) from exc
    return {'offered': True}


# ------------------------------------------------------------------ boundary expressions (BCX)
def _binding(binding: dict):
    from foamflow.services.setup_api.boundary_expressions import BoundaryBinding
    if not isinstance(binding, dict):
        raise ValidationFailed(errors=[{'path': 'binding', 'code': 'wrong_type', 'message': 'binding is an object'}])
    known = {'bcid', 'field', 'text', 'expression_id', 'function_call', 'declared_dims'}
    extra = sorted(set(binding) - known)
    missing = sorted({'bcid', 'field'} - set(binding))
    if extra or missing:
        raise ValidationFailed(errors=[{'path': f'binding.{k}', 'code': 'unknown_field', 'message': f'{k}: not a '
                                        'binding key'} for k in extra]
                               + [{'path': f'binding.{k}', 'code': 'missing', 'message': f'{k} is required'}
                                  for k in missing])
    return BoundaryBinding(**binding)


def _bcx():
    from foamflow.services.setup_api import setup_options
    return setup_options().boundary_expressions


def validate_binding(binding):
    return _bcx().validate(_binding(binding))


def plan_binding(binding):
    return _bcx().plan(_binding(binding))


def bind_binding(bcid, field, binding):
    return _bcx().bind(bcid, field, _binding(binding))


# ------------------------------------------------------------------ the table
def operations() -> list:
    mid = _p('mid', MID)
    nothing_written = 'query'
    return [
        _op('setup.materials.xpath', material_xpath, MAT + 'xpath', params=[mid], result='string',
            result_schema={'type': 'string'}, description='query: the store path of material mid'),
        _op('setup.materials.material_exists', material_exists, MAT + 'material_exists', params=[mid],
            result='boolean', result_schema={'type': 'boolean'},
            description='query: whether the open project has material mid'),
        _op('setup.materials.offered_density_specs', offered_density_specs, MAT + 'offered_density_specs',
            params=[mid], result='array', result_schema={'type': 'array', 'items': {'type': 'string'}},
            description='query: the density specifications the Material dialog offers for mid'),
        _op('setup.materials.read_density', read_density, MAT + 'read_density', params=[mid],
            result_schema=DENSITY_READ, description='query: the stored density specification and coefficients'),
        _op('setup.materials.thermos_admitted', thermos_admitted, MAT + 'thermos_admitted',
            params=[mid, _p('density_spec', {'type': 'string', 'enum': DENSITY_SPECS})],
            result_schema={'type': 'object', 'required': ['admitted', 'reason'],
                           'properties': {'admitted': {'type': 'boolean'}, 'reason': {'type': 'string'}}},
            description='query: whether the (density, specific heat, transport) triple is one v13 provides'),
        _op('setup.materials.density_problems', density_problems, MAT + 'density_problems',
            params=[mid, _p('value', DENSITY_VALUE)], result='array', result_schema=REFUSALS,
            description=f'{nothing_written}: every refusal of a density value for mid'),
        _op('setup.materials.write_density', write_density, MAT + 'write_density',
            params=[mid, _p('value', DENSITY_VALUE)], result_schema=DENSITY_READ, writes=True,
            transaction='command',
            description='edit: store a density specification (refused with validation_failed by '
                        'density_problems first); returns the stored density'),
        _op('setup.materials.clear_density_entry', clear_density_entry, MAT + 'clear_density_entry',
            params=[mid, _p('entry', {'type': 'string', 'enum': ['rPolynomial']})],
            result_schema={'type': 'object', 'required': ['removed'], 'properties': {'removed': {'type': 'boolean'}}},
            writes=True, destructive=True, transaction='command',
            description='edit: remove the stored density coefficient block (the dialog clears an emptied C)'),
        _op('setup.materials.thermo_properties_offered', thermo_properties_offered,
            MAT + 'thermo_properties_offered', params=[mid],
            result_schema={'type': 'object', 'required': ['offered', 'reason'],
                           'properties': {'offered': {'type': 'boolean'}, 'reason': {'type': 'string'}}},
            description='query: whether thermoType properties are offered for mid'),
        _op('setup.materials.read_thermo_properties', read_thermo_properties, MAT + 'read_thermo_properties',
            params=[mid], result='string', result_schema=THERMO_PROPERTIES,
            description='query: the stored thermoType properties'),
        _op('setup.materials.thermo_properties_problems', thermo_properties_problems,
            MAT + 'thermo_properties_problems', params=[mid, _p('value', {'type': 'string'})], result='array',
            result_schema=REFUSALS, description='query: every refusal of a thermoType properties value'),
        _op('setup.materials.write_thermo_properties', write_thermo_properties, MAT + 'write_thermo_properties',
            params=[mid, _p('value', THERMO_PROPERTIES)], result='string', result_schema=THERMO_PROPERTIES,
            writes=True, transaction='command',
            description='edit: store thermoType properties (only where offered); returns the stored value'),
        _op('setup.materials.thermo_type_stored', thermo_type_stored, MAT + 'thermo_type_stored', params=[mid],
            result_schema={'type': 'object', 'required': ['element', 'type', 'energy'],
                           'properties': {k: {'type': 'boolean'} for k in ('element', 'type', 'energy')}},
            description='query: which of thermoType and its type / energy leaves are stored'),
        _op('setup.materials.drop_unchosen_thermo_type', drop_unchosen_thermo_type,
            MAT + 'drop_unchosen_thermo_type',
            params=[mid, _p('leaves', THERMO_LEAVES),
                    _p('drop_empty_element', {'type': 'boolean'}, required=False, default=False)],
            result_schema={'type': 'object', 'properties': {k: {'type': 'boolean'}
                                                            for k in ('element', 'type', 'energy')}},
            writes=True, destructive=True, transaction='layer',
            description='edit: remove thermoType selector leaves a save stored as a guess (one transaction); '
                        'returns what is stored after'),
        _op('setup.materials.derived_thermo_type', derived_thermo_type, MAT + 'derived_thermo_type', params=[mid],
            result_schema={'type': 'object', 'properties': {'type': {'type': 'string'},
                                                            'energy': {'type': 'string'}}},
            description='query: the thermoType type / energy the case writer derives for mid now'),
        # radiation
        _op('setup.radiation.view_factor_patch_types', view_factor_patch_types, RAD + 'view_factor_patch_types',
            result='array', result_schema=BOUNDARY_TYPES, needs_case=False,
            description='query: the boundary types whose qr the writer emits as a view-factor fixedValue'),
        _op('setup.radiation.participating_patches', participating_patches, RAD + 'participating_patches',
            params=[_p('region', {'type': 'string'})], result='array',
            result_schema={'type': 'array', 'items': {'type': 'object', 'required': ['bcid', 'name', 'type'],
                                                      'properties': {'bcid': {'type': 'string'},
                                                                     'name': {'type': 'string'},
                                                                     'type': {'type': 'string'}}}},
            description="query: region's boundaries that take part in the view-factor exchange"),
        # rules
        _op('setup.rules.positive_absolute_temperature', positive_absolute_temperature,
            RUL + 'positive_absolute_temperature',
            params=[_p('kind', {'type': 'string', 'enum': ['piecewiseLinear', 'polynomial', 'spatial']}),
                    _p('data', {'description': 'rows (t, T) / (x, y, z, T), or the polynomial coefficient text',
                                'oneOf': [{'type': 'string'}, {'type': 'array', 'items': {'type': 'array'}},
                                          {'type': 'null'}]})],
            result='any', result_schema={'oneOf': [RULE_REFUSAL, {'type': 'null'}]}, needs_case=False,
            description='query (R5): null when every temperature is a positive absolute temperature, else the '
                        'refusal'),
        _op('setup.rules.zero_polynomial', zero_polynomial, RUL + 'zero_polynomial',
            params=[_p('text', {'type': ['string', 'null']})], result='boolean', result_schema={'type': 'boolean'},
            needs_case=False, description='query (P1): every coefficient of the text is zero'),
        _op('setup.rules.first_refusal', first_refusal, RUL + 'first_refusal',
            params=[_p('refusals', {'type': 'array', 'items': {'oneOf': [RULE_REFUSAL, {'type': 'null'}]}})],
            result='any', result_schema={'oneOf': [RULE_REFUSAL, {'type': 'null'}]}, needs_case=False,
            description='query: the first refusal of a list (null: none)'),
        _op('setup.rules.free_stream_offered', free_stream_offered, RUL + 'free_stream_offered',
            params=[_p(k, {'type': 'boolean'}) for k in ('compressible', 'multiphase', 'density_based')],
            result='boolean', result_schema={'type': 'boolean'}, needs_case=False,
            description='query: whether the picker offers Free Stream for a case in this state'),
        _op('setup.rules.offered_boundary_types', offered_boundary_types, RUL + 'offered_boundary_types',
            params=[_p(k, {'type': 'boolean'}) for k in ('compressible', 'energy', 'multiphase', 'multi_region',
                                                         'density_based')] + [_p('module', {'type': ['string', 'null'], 'description': "the case's OpenFOAM 13 solver module (null: the v13 support table is not read)"}, required=False)],  # noqa: E501
            result='array', result_schema=BOUNDARY_TYPES, needs_case=False,
            description='query: the boundary types the picker offers for a case in this state (and v13 module), in picker order'),  # noqa: E501
        _op('setup.rules.case_state', case_state, RUL + 'case_state', result_schema=CASE_STATE,
            description='query: the model flags the boundary-type rules read from the open project'),
        _op('setup.rules.free_stream_offered_now', free_stream_offered_now, RUL + 'free_stream_offered_now',
            result='boolean', result_schema={'type': 'boolean'},
            description='query: whether Free Stream is offered for the open project'),
        _op('setup.rules.free_stream_refusal', free_stream_refusal, RUL + 'free_stream_refusal',
            result='string', result_schema={'type': 'string'},
            description="query: why Free Stream is not offered now ('' when it is)"),
        _op('setup.rules.offered_boundary_types_now', offered_boundary_types_now,
            RUL + 'offered_boundary_types_now', result='array', result_schema=BOUNDARY_TYPES,
            description='query: the boundary types the picker offers for the open project'),
        _op('setup.rules.wave_offered_now', wave_offered_now, RUL + 'wave_offered_now', result='boolean',
            result_schema={'type': 'boolean'},
            description='query: whether Wave is offered (incompressible VoF with Wave Conditions authored)'),
        _op('setup.rules.generation_refusals', generation_refusals, RUL + 'generation_refusals', result='array',
            result_schema={'type': 'array', 'items': RULE_REFUSAL},
            description='query: every setup-rule refusal of the stored case; empty: generation may proceed'),
        _op('setup.rules.refuse_free_stream_type', refuse_free_stream_type, RUL + 'refuse_free_stream_type',
            params=[_p('boundary_type', {'type': 'string'})],
            result_schema={'type': 'object', 'required': ['offered'], 'properties': {'offered': {'type': 'boolean'}}},
            description='query: precondition_failed (not_offered) when boundary_type is Free Stream and the '
                        'open project does not offer it; else {offered: true}'),
        # boundary expressions with a plain binding
        _op('setup.boundary_expressions.validate_binding', validate_binding, BCX + 'validate',
            params=[_p('binding', BINDING)], result='record:ValidationReport',
            description='query (BCX-03): validate a binding given as a plain object'),
        _op('setup.boundary_expressions.plan_binding', plan_binding, BCX + 'plan',
            params=[_p('binding', BINDING)], result='record:BoundaryPlan',
            description='query (BCX-04): what binding it would write, the binding given as a plain object'),
        _op('setup.boundary_expressions.bind_binding', bind_binding, BCX + 'bind',
            params=[_p('bcid', {'type': 'integer'}), _p('field', {'type': 'string', 'minLength': 1}),
                    _p('binding', BINDING)],
            result='record:BindingRecord', writes=True, transaction='layer',
            description='edit (BCX-05): bind an expression to a boundary field, the binding a plain object'),
    ]


__all__ = ['operations']


# ------------------------------------------------------------------ supersonic rules (AB1.U3-PRR)
# Appended so no cited line above moves (FF-H712). The two FF-P034 rules the Supersonic Freestream / Inflow
# rows read (services/setup_api/rules.py supersonic_perfect_gas_phases / supersonic_inflow_multiphase_refusal)
# are routed through their layer functions, the same code the boundary dialog calls.
REGION = {'type': 'string', 'description': "a region name of the open project ('' for a single-region case)"}


def supersonic_perfect_gas_phases(region):
    return [str(m) for m in _r().supersonic_perfect_gas_phases(region)]


def supersonic_inflow_multiphase_refusal(region):
    return str(_r().supersonic_inflow_multiphase_refusal(region) or '')


_operations_before_supersonic = operations


def operations() -> list:  # noqa: F811
    return _operations_before_supersonic() + [
        _op('setup.rules.supersonic_perfect_gas_phases', supersonic_perfect_gas_phases,
            RUL + 'supersonic_perfect_gas_phases', params=[_p('region', REGION)], result='array',
            result_schema={'type': 'array', 'items': {'type': 'string'}},
            description='query: the material ids of the phases of region whose density is Perfect Gas (phase '
                        'order); supersonicFreestream needs one'),
        _op('setup.rules.supersonic_inflow_multiphase_refusal', supersonic_inflow_multiphase_refusal,
            RUL + 'supersonic_inflow_multiphase_refusal', params=[_p('region', REGION)], result='string',
            result_schema={'type': 'string'},
            description="query: why supersonicInflow cannot run on a boundary of region ('' when it can)"),
    ]
