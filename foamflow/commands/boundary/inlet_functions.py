# -*- coding: utf-8 -*-
"""``boundary.flow_rate_functions.get`` / ``.set``: the values the flow-rate
inlet hosts as a function (flow_rate_inlet_dialog.py, D1):

* ``rate`` -- the flow rate or mean velocity as a Function1 of time
  (``flowRate/rateFunction1``; flowRateInletVelocityFvPatchVectorField.C:156-194);
* ``rpm`` -- the swirl speed as a Function1 of time (``swirlCoeffs/rpmFunction1``,
  read in rpm, not in standard units: omega1.C:54-60); swirl profile only;
* ``radial`` -- the swirl radial velocity as a Function2 of time and radius
  (``swirlCoeffs/radialVelocityFunction2``); swirl profile only.

Each is ``null`` (the optional element removed: the plain value holds) or an
object ``{type, params, table, children}`` (``table`` rows ``[x, y]``,
``children`` {key: Function1 object}). Refused: a type the editor does not
offer, and what OpenFOAM 13 refuses (``Function1.validate`` /
``Function2.validate``, the message naming the value as the dialog does).

Saving rule (``host_steps``), as ``storeFunction1`` / ``storeFunction2``: a
missing element is created as a constant stub, the previous type's element
removed, the type set, the new type's element added.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps, applies

NS = 'https://foamflow.org'
FLOW_RATE = '/flowRateInlet/flowRate'
RPM_HOST = 'flowRateInlet/flowRate/swirlCoeffs/rpmFunction1'
LABELS = {'rpm': 'Swirl speed [rpm]', 'radial': 'Radial velocity [m/s]'}
_STUB = '<{0} xmlns="' + NS + '"><type>constant</type><constant>0</constant></{0}>'


def offered_function1(name: str) -> tuple:
    """The types the host's editor offers (no constant; units: RV-BC-3)."""
    from foamflow.base.function1 import Function1Type, HOSTED_TYPES, hostStandardUnits, typesForUnits
    varying = tuple(t for t in HOSTED_TYPES if t != Function1Type.CONSTANT)
    return tuple(typesForUnits(varying, hostStandardUnits(RPM_HOST) if name == 'rpm' else True))


def offered_function2() -> tuple:
    from foamflow.base.function2 import Function2Type
    return tuple(Function2Type)


def _clean(params) -> dict:
    return {str(k): str(v).strip() for k, v in (params or {}).items() if v is not None and str(v).strip()}


def function1_from(d: dict):
    """A Function1 from its object (params kept when not empty, as the editor does)."""
    from foamflow.base.function1 import Function1, Function1Type
    return Function1(type=Function1Type(d['type']), params=_clean(d.get('params')),
                     table=[tuple(str(c) for c in r) for r in d.get('table') or []],
                     children={k: function1_from(v) for k, v in (d.get('children') or {}).items()})


def function2_from(d: dict):
    from foamflow.base.function2 import Function2, Function2Type
    return Function2(type=Function2Type(d['type']), params=_clean(d.get('params')),
                     table=[tuple(str(c) for c in r) for r in d.get('table') or []],
                     children={k: _child2(d['type'], k, v) for k, v in (d.get('children') or {}).items()})


def as_dict(f) -> Optional[dict]:
    if f is None:
        return None
    return {'type': f.type.value, 'params': dict(f.params or {}), 'table': [list(r) for r in f.table or []],
            'children': {k: as_dict(c) for k, c in (f.children or {}).items()}}


def function1_steps(db, parent: str, leaf: str, f, label: str, parent_new: bool = False) -> list:
    """``storeFunction1(db, parent, leaf, f)`` as steps."""
    from foamflow.base.function1 import EXT_TYPES, Function1Type, _inner_xml, _table_body
    xpath = f'{parent}/{leaf}'
    exists = not parent_new and db.exists(xpath)
    if f is None:
        return [_bsteps.remove(xpath)] if exists else []
    steps = [] if exists else [_bsteps.add(parent, _STUB.format(leaf), label)]
    steps += [_bsteps.remove(f'{xpath}/{t.value}') for t in EXT_TYPES if exists and db.exists(f'{xpath}/{t.value}')]
    steps.append(_bsteps.setNoted(xpath + '/type', f.type.value, label, None))
    if f.type == Function1Type.CONSTANT:
        steps.append(_bsteps.setNoted(xpath + '/constant', str(f.params.get('constant', '0')), label, None))
    elif f.type == Function1Type.TABLE:
        if exists and db.exists(xpath + '/table'):
            steps.append(_bsteps.remove(xpath + '/table'))
        steps.append(_bsteps.add(xpath, f'<table xmlns="{NS}">{_table_body(f)}</table>', label))
    else:
        inner = _inner_xml(f)
        element = inner[inner.index(f'<{f.type.value}>'):]
        steps.append(_bsteps.add(xpath, element.replace(f'<{f.type.value}>', f'<{f.type.value} xmlns="{NS}">', 1),
                                 label))
    return steps


def function2_steps(db, parent: str, leaf: str, f, label: str, parent_new: bool = False) -> list:
    """``storeFunction2(db, parent, leaf, f)`` as steps."""
    from foamflow.base.function2 import Function2Type, _ELEMENT_TYPES, _esc, _type_body
    xpath = f'{parent}/{leaf}'
    exists = not parent_new and db.exists(xpath)
    if f is None:
        return [_bsteps.remove(xpath)] if exists else []
    steps = [] if exists else [_bsteps.add(parent, _STUB.format(leaf), label)]
    names = ('constant',) + tuple(t.value for t in _ELEMENT_TYPES)
    # the stub's constant is removed too (storeFunction2 removes it before adding)
    steps += [_bsteps.remove(f'{xpath}/{n}') for n in names
              if (not exists and n == 'constant') or (exists and db.exists(f'{xpath}/{n}'))]
    steps.append(_bsteps.setNoted(xpath + '/type', f.type.value, label, None))
    if f.type == Function2Type.CONSTANT:
        steps.append(_bsteps.add(xpath, f"<constant xmlns=\"{NS}\">{_esc(f.params.get('constant', '0'))}</constant>",
                                 label))
    elif f.type in _ELEMENT_TYPES:
        steps.append(_bsteps.add(xpath, f'<{f.type.value} xmlns="{NS}">{_type_body(f)}</{f.type.value}>', label))
    return steps


def host_steps(db, xpath: str, profile, rate, rpm, radial, swirl_new: bool = False) -> list:
    """The dialog's ``_writeFunction1Hosts``: the rate, then (swirl profile, its
    coefficients block in place or created by the same save) the rpm and radial."""
    base = xpath + FLOW_RATE
    steps = function1_steps(db, base, 'rateFunction1', rate, 'rate')
    if profile == 'swirl':
        steps += function1_steps(db, base + '/swirlCoeffs', 'rpmFunction1', rpm, 'rpm', swirl_new)
        steps += function2_steps(db, base + '/swirlCoeffs', 'radialVelocityFunction2', radial, 'radial', swirl_new)
    return steps


def host_refusal(rate, rpm, radial, rate_label: str, labels: Optional[dict] = None) -> Optional[tuple]:
    """``(name, code, message)`` of the first value refused, in the dialog's
    order (rate, rpm, radial): a type not offered, then OpenFOAM 13's checks."""
    from foamflow.base.function1 import hostStandardUnits
    labels = {**LABELS, **(labels or {})}
    for name, f, offered in (('rate', rate, offered_function1('rate')), ('rpm', rpm, offered_function1('rpm')),
                             ('radial', radial, offered_function2())):
        if f is None:
            continue
        if f.type not in offered:
            return name, 'not_a_choice', f'{f.type.value} is not offered for {name}'
        try:
            if name == 'rate':
                f.validate(rate_label)
            elif name == 'rpm':
                f.validate(labels['rpm'], standardUnits=hostStandardUnits(RPM_HOST))
            else:
                f.validate(labels['radial'])
        except ValueError as e:
            return name, 'out_of_range', str(e)
    return None


def _ctx(db, bcid):
    return applies.require(db, bcid, types=('flowRateInlet',), what='the flow-rate functions')


def _leaf(db, path):
    return db.getValue(path) if db.exists(path) else None


def get(bcid) -> dict:
    from foamflow.base.function1 import loadFunction1
    from foamflow.base.function2 import loadFunction2
    from ..transaction import require_case
    db = require_case()
    ctx = _ctx(db, bcid)
    base = ctx['xpath'] + FLOW_RATE
    return {'bcid': int(ctx['bcid']), 'profile': _leaf(db, base + '/profile') or 'constant',
            'rate': as_dict(loadFunction1(db, base + '/rateFunction1')),
            'rpm': as_dict(loadFunction1(db, base + '/swirlCoeffs/rpmFunction1')),
            'radial': as_dict(loadFunction2(db, base + '/swirlCoeffs/radialVelocityFunction2'))}


def set_(bcid, rate=None, rpm=None, radial=None) -> dict:
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    ctx = _ctx(db, bcid)
    base = ctx['xpath'] + FLOW_RATE
    given = {'rate': rate, 'rpm': rpm, 'radial': radial}
    errors, built = [], {}
    for name, d in given.items():
        if d is None:
            built[name] = None
            continue
        if not isinstance(d, dict) or not isinstance(d.get('type'), str):
            errors.append(FieldError(name, 'wrong_type', f'{name}: an object {{type, params, table, children}} '
                                                         f'or null'))
            continue
        try:
            built[name] = function2_from(d) if name == 'radial' else function1_from(d)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            errors.append(FieldError(name, 'not_a_choice', f'{name}: {e}'))
    if errors:
        raise ValidationFailed(errors=errors)
    profile = _leaf(db, base + '/profile') or 'constant'
    swirl = profile == 'swirl' and db.exists(base + '/swirlCoeffs')
    for name in ('rpm', 'radial'):
        if built[name] is not None and not swirl:
            raise ValidationFailed(errors=[FieldError(name, 'not_applicable',
                                                      f'{name} applies to the swirl profile only '
                                                      f'(boundary.fields.set profile=swirl first)')])
    spec = _leaf(db, base + '/specification') or ''
    from .inlet_types import FLOW_LABELS
    refused = host_refusal(built['rate'], built['rpm'], built['radial'], FLOW_LABELS.get(spec, 'Value'))
    if refused:
        raise ValidationFailed(errors=[FieldError(*refused)])
    _bsteps.apply_in_command(db, host_steps(db, ctx['xpath'], 'swirl' if swirl else profile, built['rate'],
                                            built['rpm'], built['radial']))
    return {'bcid': int(ctx['bcid']), 'written': [n for n in given if n == 'rate' or swirl]}


_F_SCHEMA = {'type': ['object', 'null'],
             'properties': {'type': {'type': 'string'}, 'params': {'type': 'object'},
                            'table': {'type': 'array', 'items': {'type': 'array'}},
                            'children': {'type': 'object'}},
             'required': ['type']}


def operations() -> list:
    from ..operations import Operation, Param
    bcid = Param('bcid', 'integer', description=applies.BCID_DESCRIPTION)
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')

    def fn(name, what):
        return Param(name, 'object', required=False, nullable=True, schema=_F_SCHEMA,
                     description=f'{what}: {{type, params, table, children}}, null removes it (the plain value '
                                 f'holds)')
    return [
        Operation('boundary.flow_rate_functions.get', 'boundary', get, (bcid,), result='object', errors=errors,
                  description='{bcid, profile, rate, rpm, radial}: the flow-rate inlet values hosted as a function '
                              '(null = the plain value)', source=__name__),
        Operation('boundary.flow_rate_functions.set', 'boundary', set_,
                  (bcid, fn('rate', 'the flow rate / mean velocity over time (Function1)'),
                   fn('rpm', 'the swirl speed over time in rpm (Function1; swirl profile)'),
                   fn('radial', 'the swirl radial velocity over time and radius (Function2; swirl profile)')),
                  result='object', errors=errors + ('persistence_failed', 'busy'), writes=True, transaction='command', refused_while_solver_runs=True,
                  description='set the flow-rate inlet values hosted as a function (each null removes it); '
                              'refused: a type not offered, what OpenFOAM 13 refuses',
                  source=__name__),
    ]


__all__ = ['offered_function1', 'offered_function2', 'function1_from', 'function2_from', 'as_dict',
           'function1_steps', 'function2_steps', 'host_steps', 'host_refusal', 'get', 'set_', 'operations']


def _child2(ftype: str, key: str, d: dict):
    """FF-0258: a Function2's child by entry name -- a Function2 where the type
    holds a Function2 there (F2_CHILDREN: scale/scale, scale/value), else a
    Function1 (F1_CHILDREN)."""
    from foamflow.base.function2 import F2_CHILDREN, Function2Type
    return function2_from(d) if key in F2_CHILDREN.get(Function2Type(ftype), ()) else function1_from(d)
