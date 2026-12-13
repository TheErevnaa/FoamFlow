# -*- coding: utf-8 -*-
"""Operations of the Advanced dialog
(``solution/numerical_conditions/advanced_dialog.py``, work package S4-2;
opened by the Numerical Conditions page's Advanced button). The rules are
``advanced_rules.py``; the dialog calls the same functions.

* ``numerics.advanced.get``: every box as the dialog opens it, and which of the
  boxes it keeps enabled.
* ``numerics.advanced.set``: OK, in one transaction. A box left out keeps what
  the dialog opened with (OK stores every box, so an unchanged box is written
  back as the dialog writes it). The YAML boxes are checked first and a
  refusal writes nothing; a text the store refuses is ``validation_failed``
  with the store's text and nothing changes; a change to a box the dialog keeps
  disabled is ``validation_failed`` (``not_editable``). Refused while a batch
  run is going (the dialog disables itself then).
"""
from __future__ import annotations

from ..errors import Busy, FieldError, ValidationFailed
from ..operations import Operation, Param
from . import advanced_rules as rules

FAMILY = 'numerics'
SRC = 'view.solution.numerical_conditions.advanced_dialog.AdvancedDialog'

_DESCRIPTIONS = {
    'minimum_static_temperature': 'Minimum Static Temperature [K], as typed',
    'maximum_static_temperature': 'Maximum Static Temperature [K], as typed',
    'minimum_pressure_factor': 'Minimum Pressure Factor (limitPressure minFactor), as typed',
    'maximum_pressure_factor': 'Maximum Pressure Factor (limitPressure maxFactor), as typed',
    'maximum_viscosity_ratio': 'Maximum Viscosity Ratio, as typed',
    'limit_pressure_min': 'Absolute Pressure Minimum [Pa] of the limitPressure constraint; blank: not written',
    'limit_pressure_max': 'Absolute Pressure Maximum [Pa] of the limitPressure constraint; blank: not written',
    'limit_temperature_phases': 'Per-Phase Temperature Limits, a YAML list of limitTemperature constraints',
    'bound_fields': 'Field Bounds, a YAML or JSON list of fv::bound constraints, e.g. [{"field": "p", "min": 100}]',
    'fixed_temperature_sources': 'Fixed Temperature Sources, the YAML list the table shows '
                                 '(see numerics.fixed_temperature_sources.format); with several regions each row names its region',
    'limit_mag_fields': 'Magnitude Limits, a YAML list of limitMag constraints: [{field: U, max: 50}]; '
                        'field and max are required',
    'patch_mean_velocity_forces': 'Patch Mean Velocity Forces, a YAML list: [{patch: inlet, Ubar: [1, 0, 0], '
                                  'relaxation: 1}]; patch and Ubar (a vector) are required',
    'limit_pressure_name': 'Limited Pressure Field: the pressure field limitPressure acts on (blank: p)',
    'limit_pressure_max_factor': 'Max Factor With Absolute Minimum, written as maxFactor beside the minimum',
    'zero_dimensional_pressure_name': 'pressure field name of zeroDimensionalFixedPressure (blank: p)',
    'zero_dimensional_density_name': 'density field name of zeroDimensionalFixedPressure (blank: rho)',
    'mean_velocity_force_field_name': 'velocity field name of meanVelocityForce (blank: U)',
    'auto_limits': 'Write automatic limitPressure / limitTemperature constraints to system/fvConstraints',
    'equation_uds': 'User-defined Scalar equation (only when a user-defined scalar exists)',
    'collateral_age': 'Age collateral field (steady cases only)',
    'collateral_heat_transfer_coefficient': 'Heat Transfer Coefficient collateral field (energy on only)',
    'collateral_mach_number': 'Mach Number collateral field (energy on only)',
    'collateral_q': 'Dynamic Pressure collateral field',
    'collateral_total_pressure': 'Total Pressure collateral field',
    'collateral_vorticity': 'Vorticity collateral field',
    'collateral_wall_heat_flux': 'Wall Heat Flux collateral field',
    'collateral_wall_shear_stress': 'Wall Shear Stress collateral field',
    'collateral_wall_y_plus': 'Wall y plus collateral field',
}

_PROPS = {k: {'type': 'string' if k in rules.TEXT_KEYS else 'boolean', 'description': _DESCRIPTIONS[k]}
          for k in rules.KEYS}
_VALUES = {'type': 'object', 'additionalProperties': False, 'properties': dict(_PROPS)}
_EDITABLE = {'type': 'object', 'additionalProperties': False,
             'properties': {k: {'type': 'boolean'} for k in rules.EDITABLE_KEYS},
             'description': 'false: the dialog keeps that box disabled (it is written back as it is)'}
_RESULT = {'type': 'object', 'additionalProperties': False,
           'properties': dict(_PROPS, editable=_EDITABLE)}


def _db():
    from ..transaction import require_case
    return require_case()


def _table(db) -> dict:
    return dict(rules.read(db), editable=rules.editable(db))


def advanced_get() -> dict:
    return _table(_db())


def _text(value, field) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValidationFailed(errors=[FieldError(field, 'wrong_type', 'a text is expected')])
    return value if isinstance(value, str) else str(value)


def _merged(opened: dict, editable: dict, given: dict) -> dict:
    out = dict(opened)
    for key, value in given.items():
        if value is None:
            continue
        if key in rules.TEXT_KEYS:
            value = _text(value, key)
        elif not isinstance(value, bool):
            raise ValidationFailed(errors=[FieldError(key, 'wrong_type', 'true or false is expected')])
        if editable.get(key, True) is False and value != opened[key]:
            raise ValidationFailed(errors=[FieldError(key, 'read_only',
                                                      f'the dialog does not let {key} change on this case')])
        out[key] = value
    return out


def advanced_set(**given) -> dict:
    from foamflow.coredb import coredb
    from ..inputs import _steps
    from .. import run_state
    if run_state.batch_running():
        raise Busy('the Advanced dialog is disabled while a batch run is going', reason='job_running')
    db = coredb.CoreDB()
    values = _merged(rules.read(db), rules.editable(db), given)
    bad = rules.limits_refusal(values) or rules.fv_yaml_refusal(values)
    if bad:
        key, code, message = bad
        raise ValidationFailed(errors=[_field_error(key, code, message)])
    _steps.apply_in_command(db, rules.steps(db, values))
    rules.apply_fv_models(db, values)
    return _table(db)


def operations() -> list:
    params = tuple(Param(k, 'string' if k in rules.TEXT_KEYS else 'boolean', required=False, default=None,
                         nullable=True, description=_DESCRIPTIONS[k] + '; left out: keeps what the dialog shows')
                   for k in rules.KEYS)
    return [
        Operation('numerics.advanced.get', FAMILY, advanced_get, (),
                  result='object', result_schema=_RESULT, errors=('no_case',),
                  description='every box of the Advanced dialog as it opens, and which boxes it keeps enabled',
                  source=SRC + '._load'),
        Operation('numerics.advanced.set', FAMILY, advanced_set, params,
                  result='object', result_schema=_RESULT, errors=_SET_ERRORS, writes=True,
                  transaction='command',
                  description='OK of the Advanced dialog: the limits, the user-defined scalar and collateral '
                  'boxes, the automatic-limits switch and the expert fvModels leaves are written in one '
                  'transaction; the two YAML boxes are checked first',
                  source=SRC + '._accept'),
    ]


# ----------------------------------------------------------------------------- API_CONVENTIONS.md 3, 4.2
_SET_ERRORS = ('validation_failed', 'busy', 'no_case', 'persistence_failed')
# a refusal kind of advanced_rules -> field code (the kind kept as ``reason``)
_FIELD_CODE = {'invalid_yaml': 'schema_refused', 'not_a_list': 'wrong_type', 'missing_key': 'missing',
               'bad_ubar': 'wrong_type'}


def _field_error(key, code, message) -> dict:
    mapped = _FIELD_CODE.get(code, code)
    return FieldError(key, mapped, message, **({'reason': code} if mapped != code else {}))


_operations = operations


def operations() -> list:
    """The five limit boxes are numbers: a JSON number or its text (decision 2), or ``$name``."""
    import dataclasses
    out = []
    for op in _operations():
        if op.id == 'numerics.advanced.set':
            op = dataclasses.replace(op, params=tuple(
                dataclasses.replace(p, type='any', schema={'type': ['string', 'number', 'null']},
                                    description=p.description.replace('; left out', ' (a number, its text or '
                                                                      '$name; 0 or more); left out'))
                if p.name in rules.LIMITS else p for p in op.params))
        out.append(op)
    return out


__all__ = ['advanced_get', 'advanced_set', 'operations']


_FIELD_CODE['bad_zone'] = 'wrong_type'      # FF-0353: a short or non-number zone generator


# ----------------------------------------------------------------------------- FF-0406
# The Flow / Energy boxes are the v13 PIMPLE/SIMPLE `flow` / `thermophysics` switches
# (advanced_rules.SOLVE, the v13 citations there): two more booleans of .get and .set.
_DESCRIPTIONS.update({
    'solve_flow': 'Solve Flow: the PIMPLE/SIMPLE flow switch (fluidSolutionControl.C:49); false writes '
                  'flow no and v13 freezes momentum and pressure; editable on a PIMPLE-loop case that is not '
                  'a structural solid',
    'solve_energy': 'Solve Energy: the PIMPLE/SIMPLE thermophysics switch (fluidSolutionControl.C:48); false '
                    'writes thermophysics no and v13 freezes the energy and species solution; editable with '
                    'the energy model on, on a PIMPLE-loop case that is not a structural solid',
})
for _k in rules.SOLVE_KEYS:
    _PROPS[_k] = {'type': 'boolean', 'description': _DESCRIPTIONS[_k]}
    _VALUES['properties'][_k] = _PROPS[_k]
    _RESULT['properties'][_k] = _PROPS[_k]
_operations_without_solve = operations


def operations() -> list:     # noqa: F811
    import dataclasses
    extra = tuple(Param(k, 'boolean', required=False, default=None, nullable=True,
                        description=_DESCRIPTIONS[k] + '; left out: keeps what the dialog shows')
                  for k in rules.SOLVE_KEYS)
    out = []
    for op in _operations_without_solve():
        if op.id == 'numerics.advanced.set':
            op = dataclasses.replace(op, params=tuple(op.params) + extra)
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_solve


# FF-0969 (2026-12-12): with several regions each entry of the four constraint lists names its region
# (advanced_rules.list_region_refusal); the refusal kinds keep their field codes.
for _key in rules.REGION_LISTS:
    _DESCRIPTIONS[_key] += '; with several regions each entry names its region (region: <name>)'
    _PROPS[_key]['description'] = _DESCRIPTIONS[_key]
del _key
