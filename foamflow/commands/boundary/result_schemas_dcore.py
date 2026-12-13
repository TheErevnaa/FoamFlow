# -*- coding: utf-8 -*-
"""FF-0286: declared result schemas for the boundary operations that had none (an open
result). Each schema states what the operation's function returns today (read from its
``return``); ``apply`` puts them on the registered operations (joined from the family's
``register``, appended at the tail of ``__init__``)."""
from __future__ import annotations

import dataclasses

_INT = {'type': 'integer'}
_STR = {'type': 'string'}
_BOOL = {'type': 'boolean'}
_STRS = {'type': 'array', 'items': _STR}
_INTS = {'type': 'array', 'items': _INT}
_NULL_STR = {'type': ['string', 'null']}
_STRUCTURAL = ['clamped', 'traction', 'free', 'hydrostatic']   # thermo_coupled_wall.STRUCTURAL_CONSTRAINTS


def _obj(_required, **props) -> dict:
    return {'type': 'object', 'required': list(_required), 'properties': props}


_SUMMARY = _obj(('preset', 'detached', 'custom_fields'), preset=_NULL_STR, detached=_BOOL, custom_fields=_STRS)
_FUNCTION = {'description': 'a Function1 / Function2 as a dict; null: the plain value',
             'oneOf': [{'type': 'null'},
                       _obj(('type', 'params', 'table', 'children'), type=_STR, params={'type': 'object'},
                            table={'type': 'array', 'items': {'type': 'array'}}, children={'type': 'object'})]}
_SCOPED = _obj(('bcid', 'scoped_name'), bcid=_INT, scoped_name=_STR)
_FORM = dict(required={'type': 'object', 'additionalProperties': _STR},
             optional={'type': 'object', 'additionalProperties': _STR},
             either_or={'type': 'array', 'items': _STRS}, source=_STR, description=_STR)

RESULTS = {
    'boundary.copy.plan': _obj(
        ('source', 'targets', 'overwrites'), source=_SCOPED,
        targets={'type': 'array', 'items': _obj(('bcid', 'scoped_name', 'type'), bcid=_INT, scoped_name=_STR,
                                                type=_STR)},
        overwrites=_STR),
    'boundary.copy': _obj(('source', 'copied'), source=_INT, copied=_INTS),
    'boundary.list': _obj(('boundaries',), boundaries={'type': 'array', 'items': _obj(
        ('bcid', 'name', 'region', 'type', 'scoped_name'), bcid=_INT, name=_STR, region=_STR,
        type=_STR, scoped_name=_STR)}),
    'boundary.type.offered': _obj(('bcid', 'type', 'types', 'presets'), bcid=_INT, type=_STR, types=_STRS,
                                  presets={'type': 'array', 'items': _obj(('name', 'state', 'reason'),
                                                                          name=_STR, state=_STR, reason={})}),
    'boundary.type.set': _obj(('bcid', 'type', 'previous', 'changed', 'couple', 'needs_couple', 'reloaded'),
                              bcid=_INT, type=_STR, previous=_STR, changed=_BOOL,
                              couple={'description': "the coupled boundary's bcid as stored ('0': none)",
                                      'type': ['string', 'null']},
                              needs_couple=_BOOL, reloaded=_INTS),
    'boundary.presets.apply': _obj(('bcid', 'preset'), bcid=_INT, preset=_STR),
    'boundary.custom_fields.set': _obj(('bcid', 'summary'), bcid=_INT, summary=_SUMMARY),
    'boundary.custom_types.catalog': _obj(('field', 'types'), field=_STR, types=_STRS, patch_type=_STR, **_FORM),
    'boundary.custom_types.check_text': _obj(('ok', 'level', 'message'), ok=_BOOL,
                                             level={'type': 'string', 'enum': ['success', 'warning', 'danger']},
                                             message=_STR),
    'boundary.custom_types.field_bc.delete': _obj(('name',), name=_STR),
    'boundary.custom_types.field_bc.save': _obj(('name', 'field'), name=_STR, field=_STR),
    'boundary.custom_types.preset.delete': _obj(('name',), name=_STR),
    'boundary.custom_types.preset.save': _obj(('name',), name=_STR),
    'boundary.custom_types.template': _obj(('text',), text=_STR),
    'boundary.flow_rate_functions.get': _obj(('bcid', 'profile', 'rate', 'rpm', 'radial'), bcid=_INT,
                                             profile=_STR, rate=_FUNCTION, rpm=_FUNCTION, radial=_FUNCTION),
    'boundary.flow_rate_functions.set': _obj(('bcid', 'written'), bcid=_INT,
                                             written={'type': 'array', 'items': {'type': 'string', 'enum': [
                                                 'rate', 'rpm', 'radial']}}),
    'boundary.phase_fields.get': _obj(('bcid', 'overrides'), bcid=_INT,
                                      overrides={'type': 'object', 'additionalProperties': {'type': 'object'},
                                                 'description': '{field: {type, value?, options...}}'}),
    'boundary.phase_fields.set': _obj(('bcid', 'fields'), bcid=_INT, fields=_STRS),
    'boundary.turbulence.get': _obj(('bcid', 'model', 'transition_sst', 'values'), bcid=_INT, model=_NULL_STR,
                                    transition_sst=_BOOL,
                                    values={'type': 'object', 'description': '{key: text, or {x, y, z} texts}'}),
    'boundary.turbulence.set': _obj(('bcid', 'model', 'written'), bcid=_INT, model=_NULL_STR, written=_STRS),
    # AB1.FX1 (2026-12-05): FF-0769 amendment 2 registered these two (thermo_coupled_wall.py) without a schema;
    # read from structural_get / structural_set's returns
    'boundary.structural.get': _obj(
        ('bcid', 'region', 'type', 'offered', 'constraint', 'stored', 'traction', 'pressure', 'rho_liquid',
         'liquid_surface_pressure', 'liquid_surface_point', 'gravity_on', 'default_constraint', 'choices', 'notices'),
        bcid=_INT, region=_STR, type={'type': 'string', 'enum': ['thermoCoupledWall', 'interface']}, offered=_BOOL,
        constraint={'type': 'string', 'enum': _STRUCTURAL}, stored=_BOOL, traction=_STR, pressure=_STR,
        rho_liquid=_NULL_STR, liquid_surface_pressure=_NULL_STR, liquid_surface_point=_NULL_STR, gravity_on=_BOOL,
        default_constraint={'type': 'string', 'enum': _STRUCTURAL},
        choices={'type': 'array', 'items': {'type': 'string', 'enum': _STRUCTURAL}}, notices=_STRS),
    'boundary.structural.set': _obj(('bcid', 'written'), bcid=_INT, written={'type': 'array', 'items': {
        'type': 'string', 'enum': ['coupledConstraint', 'constraint', 'traction', 'pressure', 'rhoLiquid',
                                   'liquidSurfacePressure', 'liquidSurfacePoint']}}),
}


def apply(registry) -> None:
    """Put each schema on its operation; one that already has a result schema is left as it is."""
    for op_id, schema in RESULTS.items():
        op = registry.operations.get(op_id)
        if op is None or op.result_schema is not None:
            continue
        registry.operations[op_id] = dataclasses.replace(op, result_schema=schema, result_open=False)


__all__ = ['RESULTS', 'apply']


# HO3 wave 2: boundary.type.reset answers as boundary.type.set (it writes through set_type).
RESULTS['boundary.type.reset'] = RESULTS['boundary.type.set']
