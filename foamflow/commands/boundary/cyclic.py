# -*- coding: utf-8 -*-
"""The cyclic pair (view/setup/boundary_conditions/cyclic_dialog.py; the
non-conformal cyclic dialog is the same dialog with another type).

Saving rule ``plan(db, bcid, couple, boundary_type, prgh, rho_inf)``: the
ordered store steps of the dialog's OK, computed from the store as it is:

1. the pair: the boundary's old partner (when another) is uncoupled, the
   boundary points at ``couple``; the same for ``couple`` towards the boundary
   (coupled_boundary_condition_dialog.py ``changeBoundaryCouple``);
2. a partner of another type takes ``boundary_type`` and its type's default
   particle interaction; the result says so (``partner_type_changed``: the
   page refreshes that row);
3. ``cyclic/prghCyclicPressure`` and ``cyclic/rhoInf`` (added when missing,
   emptied when the group is off).

``check(values, prgh_offered)`` holds the dialog's refusals: a partner must be
chosen; with the hydrostatic group on, rhoInf is a positive number.

``boundary.cyclic.get`` / ``.set`` run them on boundaries of type cyclic or
nonConformalCyclic.
"""
from __future__ import annotations

from typing import Optional

from ..inputs import _steps
from .custom_types import _refuse

NS = 'https://foamflow.org'
TYPES = ('cyclic', 'nonConformalCyclic')


def prgh_offered(db=None) -> bool:
    """The hydrostatic group shows only with a multiphase or buoyancy model (as the dialog)."""
    from foamflow.coredb.models_db import ModelsDB
    try:
        return bool(ModelsDB.anyMultiphaseRegion() or ModelsDB.isBuoyancyForceOn())
    except Exception:                                          # noqa: BLE001 - the dialog shows it then
        return True


def check(couple, prgh: bool, rho_inf: str, offered: bool) -> Optional[tuple]:
    """``(field, code, message)`` of the first refusal, else None."""
    if not couple or str(couple) == '0':
        return 'coupled_boundary', 'missing', 'Select Coupled Boundary'
    if prgh and offered:
        try:
            if float(str(rho_inf or '').strip()) <= 0:
                raise ValueError
        except ValueError:
            return 'rho_inf', 'out_of_range', 'Enter rhoInf, a positive reference density (kg/m3).'
    return None


def couple_steps(db, a: str, b: str) -> list:
    """``a`` points at ``b``; ``a``'s old partner (when another) is released."""
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(a) + '/coupledBoundary'
    current = db.getValue(xpath)
    steps = []
    if current != '0' and current != b:
        steps.append(_steps.setValue(BoundaryDB.getXPath(current) + '/coupledBoundary', '0', 'coupled_boundary'))
    steps.append(_steps.setValue(xpath, b, 'coupled_boundary'))
    return steps


def pair_plan(db, bcid, couple, boundary_type: str) -> dict:
    """``{'steps', 'partner_type_changed'}``: the pair of every coupled type
    (coupled_boundary_condition_dialog.py ``_changeCoupledBoundary``): both
    links set, old partners released, a partner of another type retyped with
    its default particle interaction."""
    from foamflow.base.model.DPM_model import DPMModelManager
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
    bcid, couple = str(bcid), str(couple)
    steps = couple_steps(db, bcid, couple)
    # the second half reads the store after the first (the first never touches the partner's own link)
    steps += couple_steps(db, couple, bcid)
    partner = BoundaryDB.getXPath(couple)
    changed = db.getValue(partner + '/physicalType') != boundary_type
    if changed:
        steps.append(_steps.setValue(partner + '/physicalType', boundary_type, 'physical_type'))
        interaction = DPMModelManager.getDefaultPatchInteractionType(BoundaryType(boundary_type))
        steps.append(_steps.setValue(partner + '/patchInteraction/type', interaction.value, 'patch_interaction'))
    return {'steps': steps, 'partner_type_changed': changed}


def plan(db, bcid, couple, boundary_type: str, prgh: bool, rho_inf: str) -> dict:
    """``{'steps', 'partner_type_changed'}``; ``prgh`` is the group as saved
    (checked and shown)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    pair = pair_plan(db, bcid, couple, boundary_type)
    steps, changed = pair['steps'], pair['partner_type_changed']
    base = BoundaryDB.getXPath(str(bcid)) + '/cyclic'
    steps.append(_steps.setValue(base + '/prghCyclicPressure', 'true' if prgh else 'false',
                                 'prgh_cyclic_pressure'))
    val = str(rho_inf or '').strip() if prgh else ''
    if val:
        if db.exists(base + '/rhoInf'):
            steps.append(_steps.setValue(base + '/rhoInf', val, 'rho_inf'))
        else:
            steps.append(_steps.add(base, f'<rhoInf xmlns="{NS}">{val}</rhoInf>', 'rho_inf'))
    elif db.exists(base + '/rhoInf'):
        steps.append(_steps.setValue(base + '/rhoInf', '', 'rho_inf'))
    return {'steps': steps, 'partner_type_changed': changed}


def read(db, bcid) -> dict:
    from foamflow.coredb.boundary_db import BoundaryDB
    xpath = BoundaryDB.getXPath(str(bcid))
    couple = db.getValue(xpath + '/coupledBoundary')
    out = {'coupled_boundary': None if couple == '0' else int(couple),
           'prgh_cyclic_pressure': (db.getBool(xpath + '/cyclic/prghCyclicPressure')
                                    if db.exists(xpath + '/cyclic/prghCyclicPressure') else False),
           'rho_inf': db.getValue(xpath + '/cyclic/rhoInf') if db.exists(xpath + '/cyclic/rhoInf') else ''}
    return out


def partners(db, bcid) -> list:
    """The boundaries the dialog's selector offers: the boundary's region, itself excluded."""
    from foamflow.coredb.boundary_db import BoundaryDB
    rname = BoundaryDB.getBoundaryRegion(str(bcid))
    return [{'bcid': int(i), 'name': n} for i, n, _t in db.getBoundaryConditions(rname) if str(i) != str(bcid)]


# ----------------------------------------------------------------- operations
def op_get(bcid) -> dict:
    from ..transaction import require_case
    from . import applies
    db = require_case()
    ctx = applies.require(db, bcid, TYPES, what='the cyclic pair')
    return {'bcid': int(ctx['bcid']), 'type': ctx['type'], **read(db, ctx['bcid']),
            'prgh_offered': prgh_offered(db), 'partners': partners(db, ctx['bcid'])}


def op_set(bcid, coupled_boundary, prgh_cyclic_pressure=False, rho_inf=None) -> dict:
    from ..transaction import require_case
    from . import applies
    db = require_case()
    ctx = applies.require(db, bcid, TYPES, what='the cyclic pair')
    offered = prgh_offered(db)
    rho_inf = _number_text('rho_inf', rho_inf)
    if prgh_cyclic_pressure and not offered:
        _refuse('prgh_cyclic_pressure', 'not_applicable',
                'the hydrostatic cyclic pressure needs a multiphase or buoyancy model')
    if coupled_boundary is not None and str(coupled_boundary) != '0':
        ids = [p['bcid'] for p in partners(db, ctx['bcid'])]
        if int(coupled_boundary) not in ids:
            _refuse('coupled_boundary', 'not_a_choice', f'no boundary {coupled_boundary} to pair with', choices=ids)
    refusal = check(coupled_boundary, bool(prgh_cyclic_pressure), rho_inf, offered)
    if refusal:
        _refuse(*refusal)
    p = plan(db, ctx['bcid'], coupled_boundary, ctx['type'], bool(prgh_cyclic_pressure) and offered,
             rho_inf or '')
    _bsteps.apply_in_command(db, p['steps'])          # a released baffle's place steps (FF-0407)
    return {'bcid': int(ctx['bcid']), 'partner_type_changed': p['partner_type_changed'],
            **read(db, ctx['bcid'])}


def _number_text(name, value):
    """API_CONVENTIONS 3: a JSON number or its text; the text is kept as given. A boolean is
    wrong_type; a text that is not a finite number is not_a_number (empty: the rule's own check)."""
    import math
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        _refuse(name, 'wrong_type', f'{name} is a number or its text')
    text = value if isinstance(value, str) else repr(value) if isinstance(value, float) else str(value)
    if text.strip():
        try:
            ok = math.isfinite(float(text))
        except ValueError:
            ok = False
        if not ok:
            _refuse(name, 'not_a_number', f'{name}: {text!r} is not a finite number')
    return text


def operations() -> list:
    from ..operations import Operation, Param
    from .applies import BCID_DESCRIPTION
    state = {'coupled_boundary': {'type': ['integer', 'null']}, 'prgh_cyclic_pressure': {'type': 'boolean'},
             'rho_inf': {'type': 'string'}}
    return [
        Operation('boundary.cyclic.get', 'boundary', op_get,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION),),
                  result='object', errors=('not_found', 'not_applicable', 'validation_failed', 'no_case'),
                  reads=True,
                  result_schema={'type': 'object', 'properties': {
                      'bcid': {'type': 'integer'}, 'type': {'type': 'string'}, **state,
                      'prgh_offered': {'type': 'boolean'},
                      'partners': {'type': 'array', 'items': {'type': 'object'}}}},
                  description='a cyclic or non-conformal cyclic boundary: its partner, the hydrostatic '
                              'pressure group and the boundaries it can pair with', source=__name__),
        Operation('boundary.cyclic.set', 'boundary', op_set,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION),
                   Param('coupled_boundary', 'integer', nullable=True,
                         description='the partner boundary (same region); null (none chosen) is refused '
                                     'as missing'),
                   Param('prgh_cyclic_pressure', 'boolean', required=False, default=False,
                         description='prghCyclicPressure (offered with a multiphase or buoyancy model)'),
                   Param('rho_inf', 'any', required=False, default=None, nullable=True,
                         schema={'oneOf': [{'type': 'number'}, {'type': 'string'}]},
                         description='reference density kg/m3 (a number or its text), required with '
                                     'prghCyclicPressure')),
                  result='object', errors=('not_found', 'not_applicable', 'validation_failed', 'no_case',
                                           'persistence_failed', 'busy'),
                  reads=True, writes=True, transaction='command', refused_while_solver_runs=True,
                  result_schema={'type': 'object', 'properties': {
                      'bcid': {'type': 'integer'}, 'partner_type_changed': {'type': 'boolean'}, **state}},
                  description='pair a cyclic or non-conformal cyclic boundary; a partner of another type '
                              'takes this type', source=__name__),
    ]


__all__ = ['TYPES', 'prgh_offered', 'check', 'couple_steps', 'pair_plan', 'plan', 'read', 'partners', 'operations']


# ------------------------------------------------------- FF-0407 (module tail)
# ``a``'s old partner is released as a pair is everywhere else
# (wall_heat_transfer.release_steps): only when it names ``a`` back, and then
# fully (coupledBoundary 0 and a thermalBaffle1D mode back to adiabatic), so a
# baffle wall is never left a baffle with no partner. A partner that does not
# name ``a`` back is not ours to break (FF-0410). Installed at the tail so no
# cited line moves (FF-H712).
def _couple_steps_releasing(db, a: str, b: str) -> list:
    """``a`` points at ``b``; ``a``'s old partner (when another, and paired with ``a``) is released."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from .wall_heat_transfer import release_steps
    a, b = str(a), str(b)
    xpath = BoundaryDB.getXPath(a) + '/coupledBoundary'
    current = str(db.getValue(xpath) or '0')
    steps = release_steps(db, a, keep=b) if current not in ('0', b) else []
    steps.append(_steps.setValue(xpath, b, 'coupled_boundary'))
    return steps


_couple_steps_releasing.__wrapped__ = couple_steps
couple_steps = _couple_steps_releasing


from . import _bsteps  # noqa: E402 - op_set applies the pair's steps, a released baffle's place steps among them


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule for prghCyclicPressure's rhoInf: v13 reads it with no default
# (prghCyclicPressureFvPatchScalarField.C:52), so a blank one is refused with that line and what to
# enter; v13 does not bound it (the jump uses rho - rhoInf, C:174), so a reference density at or
# below 0 is accepted with a warning naming the consequence (was refused as "a positive reference
# density"). The window shows the same texts (cyclic_dialog's tail calls boundary.cyclic.set).
_PCP = 'src/finiteVolume/fields/fvPatchFields/derived/prghCyclicPressure/prghCyclicPressureFvPatchScalarField.C'
RHO_INF_LABEL = 'rhoInf'
_check_before_v13 = check


def check(couple, prgh: bool, rho_inf: str, offered: bool) -> Optional[tuple]:      # noqa: F811
    """``(field, code, message)`` of the first refusal, else None."""
    from . import v13_values as _v13
    from .numbers import not_a_number_text
    if not couple or str(couple) == '0':
        return _check_before_v13(couple, prgh, rho_inf, offered)
    if prgh and offered:
        if _v13.blank(rho_inf):
            return 'rho_inf', 'missing', _v13.required_text(RHO_INF_LABEL, 'rhoInf', f'{_PCP}:52',
                                                            'the reference density in kg/m3')
        if _v13.number_of(rho_inf) is None:
            return 'rho_inf', 'not_a_number', not_a_number_text(RHO_INF_LABEL, rho_inf)
    return None


check.__wrapped__ = _check_before_v13


def cyclic_v13_warnings(prgh: bool, rho_inf) -> list:
    """[(field, message)] of the values v13 runs with but whose physics breaks."""
    from . import v13_values as _v13
    v = _v13.number_of(rho_inf) if prgh else None
    if v is not None and v <= 0:
        return [('rho_inf', _v13.warning_text(
            RHO_INF_LABEL, 'a reference density at or below 0 is not checked; the jump across the pair, '
                           '(rho - rhoInf) times the difference of g.h, then carries the whole hydrostatic '
                           'head of the fluid or more instead of its difference from the reference',
            f'{_PCP}:52,174'))]
    return []


_op_set_without_warnings = op_set


def op_set(bcid, coupled_boundary, prgh_cyclic_pressure=False, rho_inf=None) -> dict:      # noqa: F811
    out = _op_set_without_warnings(bcid, coupled_boundary, prgh_cyclic_pressure, rho_inf)
    warnings = [{'field': f, 'code': 'v13_runs', 'message': m}
                for f, m in cyclic_v13_warnings(bool(out.get('prgh_cyclic_pressure')), out.get('rho_inf'))]
    return {**out, 'warnings': warnings} if warnings else out


op_set.__wrapped__ = _op_set_without_warnings
_operations_without_warnings = operations


def operations() -> list:      # noqa: F811 - wraps the operations above
    import dataclasses
    out = []
    for op in _operations_without_warnings():
        if op.id == 'boundary.cyclic.set':
            schema = dict(op.result_schema or {})
            schema['properties'] = {**schema.get('properties', {}), 'warnings': {
                'type': 'array', 'items': {'type': 'object'},
                'description': 'values OpenFOAM 13 runs with but whose physics breaks (accepted); left out '
                               'when there are none'}}
            op = dataclasses.replace(op, result_schema=schema, fn=op_set)
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_warnings
__all__ = __all__ + ['RHO_INF_LABEL', 'cyclic_v13_warnings']
