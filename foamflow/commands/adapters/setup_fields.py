# -*- coding: utf-8 -*-
"""The seven Setup fields of ``setup_options().fields`` (SET-01) as registry
fields.

Each is a structured value kept by the Setup layer, so it is a service field
(``reader`` / ``writer``): a read is ``fields.get(<contract id>, scope)`` and
a write is ``fields.set(<contract id>, scope, value)`` of that layer, which
keeps its own checks, refusals and transaction. "Applies when" is the
layer's own ``applicable`` flag. A family that takes one of these over
removes its row here in the same change.
"""
from __future__ import annotations

from .._json import to_jsonable
from ..errors import NotApplicable
from ..fields import BOOL, CHOICE, Field, OBJECT, TEXT

# (field id, contract id, scope parameter or '', type, label, read only, words)
TABLE = (
    ('materials.{mid}.density_spec', 'material.densitySpec', 'mid', OBJECT, 'Density',
     False, 'the material kind offers the specification'),
    ('materials.{mid}.thermo_properties', 'material.thermoProperties', 'mid', CHOICE, 'Thermo properties',
     False, 'the material admits a liquid thermo model'),
    ('boundary.{bcid}.wall.prescribed_normal_velocity', 'wall.prescribedNormalVelocity', 'bcid', OBJECT,
     'Prescribed normal velocity', False, 'the boundary is a wall'),
    ('boundary.{bcid}.wall.mrf_zone', 'wall.mrfZone', 'bcid', TEXT, 'MRF zone', False,
     'the boundary is a wall and the region has an MRF zone'),
    ('numerics.implicit_phase_pressure', 'numerical.implicitPhasePressure', '', BOOL,
     'Implicit phase pressure', False, 'the solver is multiphaseEuler'),
    ('models.radiation.{region}.view_factor_patch_types', 'radiation.viewFactor.patchTypes', 'region', OBJECT,
     'View factor patch types', True, 'always (derived, read only)'),
    ('boundary.{bcid}.free_stream_offered', 'boundary.freeStream.offered', 'bcid', BOOL,
     'Free stream offered', False, 'the boundary type picker offers Free Stream'),
)

SHAPES = {
    'material.densitySpec': "{'specification': text, <coefficient>: number, ...}",
    'wall.prescribedNormalVelocity': "null (off) or {'amplitude': [x, y, z], 'frequency', 'rampDuration', "
                                     "'fixTangentialInflow'}",
    'radiation.viewFactor.patchTypes': 'open',
}


def _api():
    from foamflow.services.setup_api import setup_options
    return setup_options().fields


def _scope(scope_param: str, params: dict):
    return params[scope_param] if scope_param else ''


def _reader(contract: str, scope_param: str):
    def read(_db, params):
        return to_jsonable(_api().get(contract, _scope(scope_param, params)).value)
    return read


def _writer(contract: str, scope_param: str):
    def write(_db, params, value):
        _api().set(contract, _scope(scope_param, params), value)
    return write


# FF-0741: a setup_api validation code -> the published field code (the setup_api code kept as ``reason``)
_FIELD_CODE = {'type': 'wrong_type', 'enum': 'not_a_choice', 'not_offered': 'not_a_choice',
               'unknown_key': 'unknown_field', 'scope': 'not_applicable', 'not_an_mrf_zone': 'not_applicable',
               'thermo_not_admitted': 'not_applicable', 'coefficient_required': 'missing',
               'polynomial_required': 'missing', 'store_refused': 'schema_refused',
               'store_missing_block': 'schema_refused', 'zero_polynomial': 'schema_refused',
               'enabled_mismatch': 'schema_refused', 'target_mismatch': 'schema_refused'}


def _field_error(fid: str, e: dict):
    from ..errors import FIELD_CODES, FieldError
    code = str(e.get('code', ''))
    extra = {} if code in FIELD_CODES else {'reason': code}
    return FieldError(fid, code if code in FIELD_CODES else _FIELD_CODE.get(code, 'schema_refused'),
                      str(e.get('message', '')), path=str(e.get('path', '')), **extra)


def _validator(fid: str, contract: str, scope_param: str):
    def validate(_db, params, value):
        report = _api().validate(contract, _scope(scope_param, params), value)
        return [_field_error(fid, e) for e in report.errors]
    return validate


def _applies(contract: str, scope_param: str):
    def applies(_db, params):
        got = _api().get(contract, _scope(scope_param, params))
        return None if got.applicable else (got.reason or 'not applicable')
    return applies


def fields() -> list:
    out = []
    for fid, contract, scope, ftype, label, read_only, words in TABLE:
        out.append(Field(
            id=fid, type=ftype, label=label, applies_when=words, applies=_applies(contract, scope),
            read_only=read_only, reader=_reader(contract, scope),
            writer=None if read_only else _writer(contract, scope),
            validator=None if read_only else _validator(fid, contract, scope),
            choices=('', 'liquid') if contract == 'material.thermoProperties' else (),
            value_schema=SHAPES.get(contract, ''),
            source=f'foamflow.services.setup_api.fields [{contract}]'))
    return out


__all__ = ['fields', 'TABLE', 'NotApplicable']


# ---- FF-0256 (2026-11-21; module tail): boundary.freeStream.offered changes a boundary's type through
# boundary.type.set's function (services/setup_api/fields.py tail), so it is refused while the solver
# runs, as that operation is (refused_while_solver_runs=True there).
_BUSY_CONTRACTS = ('boundary.freeStream.offered',)
_fields_never_busy = fields


def fields() -> list:  # noqa: F811 - wraps the fields above
    import dataclasses
    return [dataclasses.replace(f, refused_while_solver_runs=True)
            if f.source == f'foamflow.services.setup_api.fields [{_BUSY_CONTRACTS[0]}]' else f
            for f in _fields_never_busy()]


fields.__wrapped__ = _fields_never_busy
