# -*- coding: utf-8 -*-
"""Composition of one mixture (``<host>/species/mixture[mid]``) on a boundary,
the initial values or a section.

A mixture group is either the host's own material (always on) or optional:
an initialisation section's mixture, or a secondary-phase mixture on a
boundary (LWB-054). An optional group's state is the element itself: present
means on (a section's mixture also carries ``disabled``); unticking removes
the element in the host's batch, so a refused or cancelled save keeps it
(FA-A44-1).

Rule (one ``plan``), with ``context`` = {'on', 'optional', 'checked', 'mid',
'mixture_name', 'species': [[specie mid, name], ...]}, ``stored`` =
{'base_exists', 'mixture_exists'} and ``values`` = {specie mid: text}:

* not a mixture: nothing;
* optional and unticked: remove the stored element;
* optional, ticked, the species element not yet in the store (a section
  created in the same batch, whose XML carries the mixture disabled): turn
  it on and write each value ('' as '0') in the batch; a value that is not a
  number stops the save without a message;
* optional, ticked, element stored: create the mixture now (its own
  transaction, values 0) and turn it on, then as below;
* every value is written in the batch; a value that is not a number, or a
  sum of 0, refuses the save (``refusal`` says which, ``notify`` whether the
  window shows it).
"""
from __future__ import annotations

import math

from . import _steps
from ._targets import TARGET_DESCRIPTION, resolve

SUBPATH = '/species'


def mixture_path(species_xpath: str, mid) -> str:
    return f'{species_xpath}/mixture[mid="{mid}"]'


def specie_path(mixture_xpath: str, smid) -> str:
    return f'{mixture_xpath}/specie[mid="{smid}"]/value'


def stored_state(db, species_xpath: str, mid) -> dict:
    return {'base_exists': bool(db.exists(species_xpath)),
            'mixture_exists': bool(db.exists(mixture_path(species_xpath, mid)))}


def read(db, species_xpath: str, mid, smids, optional: bool) -> dict:
    """What the window shows on open: {'present', 'on', 'values': {smid: text}}."""
    xpath = mixture_path(species_xpath, mid)
    present = db.exists(xpath)
    if optional:
        on = present
        if present:
            try:
                on = db.getAttribute(xpath, 'disabled') != 'true'
            except LookupError:
                on = True
        values = {}
        for smid in smids:
            value = '0'
            if present and db.exists(specie_path(xpath, smid)):
                value = db.getValue(specie_path(xpath, smid))
            values[smid] = value
        return {'present': present, 'on': on, 'values': values}
    if present:
        return {'present': True, 'on': True, 'values': {s: db.getValue(specie_path(xpath, s)) for s in smids}}
    return {'present': False, 'on': False, 'values': {s: '0' for s in smids}}


def plan(species_xpath: str, context: dict, stored: dict, values: dict) -> dict:
    """{'now': steps to run at once, 'steps': steps for the batch, 'ok': bool,
    'refusal': None | {'code': 'not_a_number' | 'sum_zero', 'name', 'notify'}}."""
    out = {'now': [], 'steps': [], 'ok': True, 'refusal': None}
    if not context['on']:
        return out
    xpath = mixture_path(species_xpath, context['mid'])
    steps = out['steps']
    if context['optional'] and not context['checked']:
        if stored['base_exists'] and stored['mixture_exists']:
            steps.append(_steps.remove(xpath))
        return out
    if context['optional']:
        if not stored['base_exists']:
            steps.append(_steps.set_attribute(xpath, 'disabled', 'false'))
            for smid, name in context['species']:
                text = values[smid]
                steps.append(_steps.setValue(specie_path(xpath, smid), text or '0', name))
                try:
                    float(text or 0)
                except ValueError:
                    out['ok'] = False
                    out['refusal'] = {'code': 'not_a_number', 'name': name, 'notify': False}
                    return out
            return out
        # Create-on-save: the per-phase mixture element only exists once the
        # user opts in; the disabled attribute is set in place, tolerated
        # where the schema does not declare it (BC mixtures).
        if not stored['mixture_exists']:
            entries = ''.join(f'<specie><mid>{smid}</mid><value>0</value></specie>'
                              for smid, _name in context['species'])
            out['now'].append(_steps.add(species_xpath,
                                         f'<mixture xmlns="https://foamflow.org">'
                                         f'<mid>{context["mid"]}</mid>{entries}</mixture>'))
        out['now'].append(_steps.set_attribute(xpath, 'disabled', 'false', tolerate=True))
    total = 0
    for smid, name in context['species']:
        text = values[smid]
        steps.append(_steps.setValue(specie_path(xpath, smid), text, name))
        try:
            total += float(text)
        except ValueError:
            out['ok'] = False
            out['refusal'] = {'code': 'not_a_number', 'name': name, 'notify': True}
            return out
    if total == 0:
        out['ok'] = False
        out['refusal'] = {'code': 'sum_zero', 'name': context['mixture_name'], 'notify': True}
    return out


def _not_offered(field: str, why: str):
    """A value for a control the window does not offer here: refused per field
    (validation_failed, field code not_applicable; API_CONVENTIONS 4.3)."""
    from ..errors import FieldError, ValidationFailed
    raise ValidationFailed(errors=[FieldError(field, 'not_applicable', why)])


def _context(db, target, mixture):
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from ..errors import NotApplicable, NotFound
    where = resolve(db, target)
    primary = str(RegionDB.getMaterial(where['region']))
    mid = primary if mixture is None else str(mixture)
    if mid != primary:
        if where['kind'] != 'boundary':
            _not_offered('mixture', 'only a boundary takes a secondary-phase mixture')
        if mid not in [str(m) for m in RegionDB.getSecondaryMaterials(where['region'])]:
            raise NotFound(f'material {mid} is not a phase of this region', field='mixture')
    if MaterialDB.getType(mid) != MaterialType.MIXTURE:
        if mixture is not None:         # a phase the window lists only when it is a mixture
            _not_offered('mixture', f'material {mid} is not a mixture')
        raise NotApplicable(f'material {mid} is not a mixture', field='mixture')
    species_xpath = where['xpath'] + SUBPATH
    if not db.exists(species_xpath):
        raise NotApplicable('this target holds no species', field='target')
    optional = where['kind'] == 'section' or mid != primary
    species = [[str(s), n] for s, n in MaterialDB.getSpecies(mid).items()]
    return species_xpath, {'on': True, 'optional': optional, 'mid': mid, 'species': species,
                           'mixture_name': MaterialDB.getName(mid)}


def get(target: dict, mixture=None) -> dict:
    from ..transaction import require_case
    db = require_case()
    species_xpath, ctx = _context(db, target, mixture)
    shown = read(db, species_xpath, ctx['mid'], [s for s, _ in ctx['species']], ctx['optional'])
    return {'target': target, 'mixture': ctx['mid'], 'optional': ctx['optional'],
            'enabled': shown['on'] if ctx['optional'] else True,
            'names': {s: n for s, n in ctx['species']}, 'values': shown['values']}


def set_(target: dict, values=None, mixture=None, enabled=None) -> dict:
    from foamflow.coredb import coredb
    from ..errors import FieldError, NotApplicable, ValidationFailed
    db = coredb.CoreDB()
    species_xpath, ctx = _context(db, target, mixture)
    names = {s: n for s, n in ctx['species']}
    values = {str(k): v for k, v in (values or {}).items()}
    errors = [FieldError(f'values.{k}', 'unknown_field', f'no specie {k!r} in this mixture')
              for k in values if k not in names]
    errors += [FieldError(f'values.{k}', 'wrong_type', 'a ratio is a number or its text')
               for k, v in values.items()
               if k in names and (isinstance(v, bool) or not isinstance(v, (int, float, str)))]
    if errors:
        raise ValidationFailed(errors=errors)
    if enabled is not None and not ctx['optional']:
        _not_offered('enabled', "this mixture is the host's own material and is always on")
    shown = read(db, species_xpath, ctx['mid'], list(names), ctx['optional'])
    checked = shown['on'] if enabled is None else bool(enabled)
    texts = {k: (values[k] if isinstance(values[k], str) else str(values[k])) if k in values
             else shown['values'][k] for k in names}
    if not ctx['optional'] or checked:
        total = 0.0
        for k, t in texts.items():
            try:
                if not math.isfinite(float(t)):     # nan / inf are not numbers here (SHP3, decision 2)
                    raise ValueError(t)
                total += float(t)
            except ValueError:
                errors.append(FieldError(f'values.{k}', 'empty' if not t.strip() else 'not_a_number',
                                         f'Species {names[k]} must be a number'))
        if errors:
            raise ValidationFailed(errors=errors)
        if total == 0:
            raise ValidationFailed(errors=[FieldError(
                'values', 'out_of_range',
                f'The sum of the composition ratios of the mixture "{ctx["mixture_name"]}" is 0.',
                rule='sum_zero')])
    context = dict(ctx, checked=checked)
    result = plan(species_xpath, context, stored_state(db, species_xpath, ctx['mid']), texts)
    _steps.apply_in_command(db, result['now'])
    _steps.apply_in_command(db, result['steps'])
    return {'target': target, 'mixture': ctx['mid'], 'enabled': checked if ctx['optional'] else True,
            'written': [s['xpath'] for s in result['now'] + result['steps']]}


def operations() -> list:
    from ..operations import Operation, Param
    target = Param('target', 'object', description=TARGET_DESCRIPTION)
    mixture = Param('mixture', 'string', required=False, nullable=True,
                    description="the mixture's material id; default the host's own material. A boundary "
                                'also takes a secondary-phase mixture (optional group)')
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')
    return [
        Operation('inputs.species.get', 'inputs', get, (target, mixture), result='object', errors=errors,
                  description='{target, mixture, optional, enabled, names, values}: one mixture composition',
                  source=__name__),
        Operation('inputs.species.set', 'inputs', set_,
                  (target, Param('values', 'object', required=False, nullable=True,
                                 description='{specie id: ratio}; species left out keep the value the '
                                             'window shows'),
                   mixture,
                   Param('enabled', 'boolean', required=False, nullable=True,
                         description='an optional group (section, secondary phase): on or off; '
                                     'default unchanged')),
                  result='object', errors=errors + ('persistence_failed',), writes=True,
                  transaction='command',
                  description='write one mixture composition (numbers, sum not 0) in one transaction',
                  source=__name__),
    ]


__all__ = ['SUBPATH', 'mixture_path', 'specie_path', 'stored_state', 'read', 'plan', 'operations']


# ------------------------------------------------------- BND2 (local API review G-S2, 2026-11-19; module tail)
# inputs.species.set writes the setup the running solver works on (boundary.fields.set delegates its group here),
# so it is refused while the solver runs (busy, said with the general reason; accepted once the run
# stops), as boundary.fields.set is. Installed at the tail so no cited line moves (FF-H712).
_operations_without_busy = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    out = []
    for op in _operations_without_busy():
        if op.writes:
            op = dataclasses.replace(op, refused_while_solver_runs=True,
                                     errors=tuple(op.errors) + (('busy',) if 'busy' not in op.errors else ()))
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_busy
