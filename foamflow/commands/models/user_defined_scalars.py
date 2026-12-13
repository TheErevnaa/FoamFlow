# -*- coding: utf-8 -*-
"""User-defined scalars (work package S1-6 part A): the User-defined Scalars
dialog (``foamflow/view/setup/models/user_defined_scalars_dialog.py``) and
its per-scalar Add / Edit dialog (``user_defined_scalar_dialog.py``).

``models.user_defined_scalars.list``  the stored scalars (the template 0 left
                                      out) and the targets the Add dialog offers
``models.user_defined_scalars.save``  the dialog's OK: its table, in table
                                      order, as ``items`` of
                                      ``{action: add | update | remove, ...}``,
                                      in one transaction

A scalar is a plain dict: ``scalar_id`` (update / remove), ``field_name``,
``region``, ``material``, ``specification_method`` (``none`` | ``constant`` |
``laminarAndTurbulentViscosity``; DF-22: v13 has no default), ``constant_diffusivity``,
``laminar_viscosity_coefficient``, ``turbulent_viscosity_coefficient``,
``schemes_field`` (``scalar`` | ``field``), ``n_corr``. On update a key left
out keeps its stored value.

The command refuses what the dialogs would not let through: a field name that
is empty, not a word, reserved (T only while energy is off), or already in
use; a target the Add dialog does not offer; an empty diffusivity of the
chosen method; removing a scalar a monitor uses (the dialog's sentence).
"""
from __future__ import annotations

import re

from ..errors import FieldError, NotFound, PreconditionFailed, ValidationFailed

RESERVED_FIELDS = ('alphat', 'epsilon', 'k', 'nut', 'nuTilda', 'omega', 'p', 'p_rgh', 'T',
                   'U', 'Ux', 'Uy', 'Uz', 'rho')
NAME = re.compile(r'[A-Za-z][A-Za-z0-9]*')
METHODS = ('none', 'constant', 'laminarAndTurbulentViscosity')  # DF-22: v13 none offered
SCHEMES = ('scalar', 'field')
ALL_MATERIALS_MID = '0'
REFERENCED = 'The selected scalar has been set as a monitoring field.'
KEYS = {'field_name': 'fieldName', 'region': 'rname', 'material': 'material',
        'specification_method': 'specificationMethod', 'constant_diffusivity': 'constantDiffusivity',
        'laminar_viscosity_coefficient': 'laminarViscosityCoefficient',
        'turbulent_viscosity_coefficient': 'turbulentViscosityCoefficient',
        'schemes_field': 'schemesField', 'n_corr': 'nCorr'}


def as_dict(scalar) -> dict:
    out = {'scalar_id': int(scalar.scalarID)}
    for key, attr in KEYS.items():
        value = getattr(scalar, attr)
        if key == 'specification_method':
            value = value.value if value is not None else ''   # DF-22: '' = not chosen yet
        out[key] = value
    return out


def reserved_field_allowed(name: str) -> bool:
    """scalarTransport tutorials solve a passive scalar named T with energy
    off; T stays protected while Energy is on."""
    from foamflow.coredb.models_db import ModelsDB
    return name == 'T' and not ModelsDB.isEnergyModelOn()


def name_problem(name: str):
    """The Add dialog's own sentence for a field name it refuses, else None
    (uniqueness is checked against the table by the caller)."""
    if not name:
        return 'Field Name is required.'
    if name in RESERVED_FIELDS and not reserved_field_allowed(name):
        return 'Field Name is not available.'
    if not NAME.fullmatch(name):
        return 'Field Name is not available.'
    return None


def targets() -> dict:
    """What the Add dialog's target combo offers."""
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    if ModelsDB.anyMultiphaseRegion():
        return {'kind': 'material',
                'choices': [ALL_MATERIALS_MID] + [str(mid) for mid, _n, _a, _b in MaterialDB.getMaterials()]}
    if RegionDB.isMultiRegion():
        return {'kind': 'region',
                'choices': [r for r in coredb.CoreDB().getRegions() if RegionDB.getRegionProperties(r).isFluid()]}
    return {'kind': None, 'choices': []}


def list_scalars() -> dict:
    from ..transaction import require_case
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    db = require_case()
    return {'scalars': [as_dict(UserDefinedScalarsDB.getUserDefinedScalar(sid))
                        for sid, _ in db.getUserDefinedScalars()],
            'template': as_dict(UserDefinedScalarsDB.getUserDefinedScalar(0)),
            'targets': targets()}


def _refuse(index, field, message, code='schema_refused', **extra):
    path = f'items[{index}].{field}'
    raise ValidationFailed(f'{path}: {message}', errors=[FieldError(path, code, message, **extra)])


def _scalar(base, given: dict, index: int):
    """``base`` (a UserDefinedScalar) with the given keys put on it."""
    from dataclasses import replace
    from foamflow.coredb.scalar_model_db import ScalarSpecificationMethod
    unknown = set(given) - set(KEYS) - {'scalar_id', 'action'}
    if unknown:
        _refuse(index, sorted(unknown)[0], 'unknown key', 'unknown_field', reason='unknown_param')
    changes = {}
    for key, attr in KEYS.items():
        if key not in given:
            continue
        value = given[key]
        if key == 'specification_method':
            if value not in METHODS:
                _refuse(index, key, f'{value!r} is not one of {", ".join(METHODS)}', 'not_a_choice', reason='choice_refused')
            value = ScalarSpecificationMethod(value)
        elif key == 'schemes_field':
            if value not in SCHEMES:
                _refuse(index, key, f'{value!r} is not one of {", ".join(SCHEMES)}', 'not_a_choice', reason='choice_refused')
        elif key == 'n_corr':
            value = str(value)
            if not value.isdigit():
                _refuse(index, key, 'a whole number >= 0 is required', 'wrong_type', reason='type_refused')
        else:
            if not isinstance(value, str):
                _refuse(index, key, 'a string is required', 'wrong_type', reason='type_refused')
        changes[attr] = value
    return replace(base, **changes)


def _check_scalar(scalar, index, target_info):
    from foamflow.coredb.scalar_model_db import ScalarSpecificationMethod
    if target_info['kind'] == 'material' and str(scalar.material) not in target_info['choices']:
        _refuse(index, 'material', f'{scalar.material!r} is not offered', 'not_a_choice', reason='choice_refused')
    if target_info['kind'] == 'region' and scalar.rname not in target_info['choices']:
        _refuse(index, 'region', f'{scalar.rname!r} is not a fluid region', 'not_a_choice', reason='choice_refused')
    if scalar.specificationMethod is None:
        # DF-22 (2026-12-07): v13 reads `diffusivity` with no default (scalarTransport.C:178)
        _refuse(index, 'specification_method',
                'The diffusivity specification method is required: choose none (pure advection), '
                'constant (enter D) or laminarAndTurbulentViscosity (enter both coefficients); '
                'OpenFOAM v13 scalarTransport has no default (scalarTransport.C:178).', 'empty',
                reason='required')
    if scalar.specificationMethod == ScalarSpecificationMethod.NONE:
        pass                                      # pure advection: no coefficient is read
    elif scalar.specificationMethod == ScalarSpecificationMethod.CONSTANT:
        if not str(scalar.constantDiffusivity or '').strip():
            _refuse(index, 'constant_diffusivity', 'Diffusivity is required.')
    else:
        if not str(scalar.laminarViscosityCoefficient or '').strip():
            _refuse(index, 'laminar_viscosity_coefficient', 'Laminar Viscosity Coefficient is required.')
        if not str(scalar.turbulentViscosityCoefficient or '').strip():
            _refuse(index, 'turbulent_viscosity_coefficient', 'Turbulent Viscosity Coefficient is required.')


def save(items: list) -> dict:
    """UserDefinedScalarsDialog._save: the table rows in order (Add, Edit and
    Remove), one transaction."""
    from foamflow.coredb import coredb
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    db = coredb.CoreDB()
    stored = {int(sid) for sid, _ in db.getUserDefinedScalars()}
    names = {UserDefinedScalarsDB.getUserDefinedScalar(sid).fieldName: sid for sid in stored}
    target_info = targets()
    plan = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            _refuse(index, 'action', 'an object is required', 'wrong_type', reason='type_refused')
        action = item.get('action')
        if action not in ('add', 'update', 'remove'):
            _refuse(index, 'action', "one of 'add', 'update', 'remove' is required", 'not_a_choice', reason='choice_refused')
        if action == 'add':
            scalar = _scalar(UserDefinedScalarsDB.getUserDefinedScalar(0), item, index)
            problem = name_problem(scalar.fieldName)
            if problem is None and scalar.fieldName in names:
                problem = 'Field Name already exists.'
            if problem:
                _refuse(index, 'field_name', problem)
            _check_scalar(scalar, index, target_info)
            names[scalar.fieldName] = 0
            plan.append(('add', scalar))
            continue
        sid = item.get('scalar_id')
        if not isinstance(sid, int) or isinstance(sid, bool) or sid not in stored:
            raise NotFound(f'items[{index}].scalar_id: no user-defined scalar {sid!r}',
                           field=f'items[{index}].scalar_id')
        current = UserDefinedScalarsDB.getUserDefinedScalar(sid)
        if action == 'remove':
            if UserDefinedScalarsDB.isReferenced(sid):
                raise PreconditionFailed(REFERENCED, reason='referenced', scalar_id=sid)
            names.pop(current.fieldName, None)
            stored.discard(sid)
            plan.append(('remove', sid))
            continue
        if 'field_name' in item and item['field_name'] != current.fieldName:
            _refuse(index, 'field_name', 'a stored scalar keeps its field name')
        scalar = _scalar(current, item, index)
        _check_scalar(scalar, index, target_info)
        plan.append(('update', scalar))
    result = {'added': [], 'updated': [], 'removed': []}
    for action, value in plan:
        if action == 'remove':
            UserDefinedScalarsDB.removeUserDefinedScalar(db, value)
            result['removed'].append(value)
        elif action == 'update':
            UserDefinedScalarsDB.updateUserDefinedScalar(db, value)
            result['updated'].append(value.scalarID)
        else:
            UserDefinedScalarsDB.addUserDefinedScalar(db, value)
            result['added'].append(value.fieldName)
    return result


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/user_defined_scalars_dialog.py '
    return [
        Operation('models.user_defined_scalars.list', 'models', list_scalars, (), result='object',
                  errors=('no_case',),
                  description='{scalars, template, targets}: the stored scalars as plain dicts, the Add '
                              "dialog's starting values and the targets it offers",
                  source=src + 'UserDefinedScalarsDialog._load'),
        Operation('models.user_defined_scalars.save', 'models', save,
                  (Param('items', 'array',
                         description='the table in order: {action: add | update | remove, scalar_id (update / '
                                     'remove), field_name, region, material, specification_method, '
                                     'constant_diffusivity, laminar_viscosity_coefficient, '
                                     'turbulent_viscosity_coefficient, schemes_field, n_corr}'),),
                  result='object',
                  errors=('validation_failed', 'not_found', 'precondition_failed', 'no_case',
                          'persistence_failed'),
                  description='{added, updated, removed}: the dialog OK in one transaction (a model that '
                              'refuses the change raises its own message)',
                  writes=True, transaction='command', source=src + 'UserDefinedScalarsDialog._save'),
    ]
