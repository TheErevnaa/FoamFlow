# -*- coding: utf-8 -*-
"""Volume fractions of the secondary materials, on one boundary, the initial
values or one section (``<host>/volumeFractions``).

Rules: each fraction is a number in [0, 1] and their sum is at most 1. A
material with no stored row gets one (the row is created with the value);
a stored row is written only when its text changed.
"""
from __future__ import annotations

import math
from typing import Optional

from . import _steps
from ._targets import TARGET_DESCRIPTION, resolve

SUBPATH = '/volumeFractions'
MIN_FRACTION = 0.0
MAX_FRACTION = 1.0

#: refusal code -> the window's message
MESSAGES = {
    'negative': 'Fraction should have positive value',
    'above_one': 'Fraction should be less than or equal to 1.0',
    'sum_above_one': 'Sum of fractions should be less than or equal to 1.0',
}


def fraction_path(xpath: str, mid) -> str:
    fractionPath = xpath + f'/volumeFraction[material="{mid}"]/fraction'
    return fractionPath


def stored_fraction(db, xpath: str, mid) -> Optional[str]:
    try:
        return db.getValue(fraction_path(xpath, mid))
    except LookupError:  # the material should be added if it is not there
        return None


def read(db, xpath: str, mids) -> dict:
    """{mid: text} as the window shows it on open ('0' when there is no row)."""
    out = {}
    for mid in mids:
        value = stored_fraction(db, xpath, mid)
        out[mid] = '0' if value is None else value
    return out


def refusal(values: dict) -> Optional[dict]:
    """The first rule ``values`` ({mid: text}) breaks, in the window's order:
    ``{'code', 'mid'}`` or None. A text that is not a number raises
    ``ValueError`` (``float``'s own), as the window always has."""
    total = 0.0  # Sum of secondary material fractions
    for mid, text in values.items():
        value = float(text)
        if value < MIN_FRACTION:
            return {'code': 'negative', 'mid': mid}
        if value > MAX_FRACTION:
            return {'code': 'above_one', 'mid': mid}
        total += value
    if total > MAX_FRACTION:
        return {'code': 'sum_above_one', 'mid': None}
    return None


def plan(xpath: str, rows: list, stored: dict) -> list:
    """Steps for ``rows`` (``[{'mid', 'label', 'text'}]``); ``stored`` is
    {mid: stored text or None}."""
    steps = []
    for row in rows:
        mid, text = row['mid'], row['text']
        saved = stored.get(mid)
        if saved is None:
            steps.append(_steps.add(xpath,
                                    f'''
                                            <volumeFraction xmlns="https://foamflow.org">
                                                <material>{mid}</material>
                                                <fraction>{text}</fraction>
                                            </volumeFraction>
                                        ''',
                                    row['label']))
        elif text != saved:
            steps.append(_steps.setValue(fraction_path(xpath, mid), text, row['label']))
    return steps


def _context(db, target):
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from ..errors import NotApplicable
    where = resolve(db, target)
    if not ModelsDB.anyMultiphaseRegion():
        raise NotApplicable('the multiphase model is off', field='target')
    mids = list(RegionDB.getSecondaryMaterials(where['region']))
    if not mids:
        raise NotApplicable('the region has no secondary material', field='target')
    xpath = where['xpath'] + SUBPATH
    if not db.exists(xpath):
        raise NotApplicable('this target holds no volume fractions', field='target')
    return xpath, {str(m): MaterialDB.getName(m) for m in mids}


def get(target: dict) -> dict:
    from ..transaction import require_case
    db = require_case()
    xpath, names = _context(db, target)
    return {'target': target, 'names': names, 'values': read(db, xpath, list(names))}


def set_(target: dict, values: dict) -> dict:
    from foamflow.coredb import coredb
    from ..errors import FieldError, ValidationFailed
    db = coredb.CoreDB()
    xpath, names = _context(db, target)
    values = {str(k): v for k, v in values.items()}
    errors = [FieldError(f'values.{k}', 'unknown_field', f'no secondary material {k!r} here')
              for k in values if k not in names]
    errors += [FieldError(f'values.{k}', 'wrong_type', 'a fraction is a number or its text')
               for k, v in values.items()
               if k in names and (isinstance(v, bool) or not isinstance(v, (int, float, str)))]
    if errors:
        raise ValidationFailed(errors=errors)
    shown = read(db, xpath, list(names))
    texts = {k: (values[k] if isinstance(values[k], str) else str(values[k])) if k in values else shown[k]
             for k in names}
    for k, t in texts.items():
        try:
            if not math.isfinite(float(t)):     # nan / inf pass every range test (SHP3, decision 2)
                raise ValueError(t)
        except ValueError:
            errors.append(FieldError(f'values.{k}', 'empty' if not t.strip() else 'not_a_number',
                                     f'Volume fraction of {names[k]} must be a number'))
    if errors:
        raise ValidationFailed(errors=errors)
    broken = refusal(texts)
    if broken:
        field = f'values.{broken["mid"]}' if broken['mid'] else 'values'
        raise ValidationFailed(errors=[FieldError(field, 'out_of_range', MESSAGES[broken['code']],
                                                  rule=broken['code'])])
    rows = [{'mid': k, 'label': names[k], 'text': t} for k, t in texts.items()]
    steps = plan(xpath, rows, {k: stored_fraction(db, xpath, k) for k in names})
    _steps.apply_in_command(db, steps)
    return {'target': target, 'written': [s['xpath'] for s in steps]}


def operations() -> list:
    from ..operations import Operation, Param
    target = Param('target', 'object', description=TARGET_DESCRIPTION)
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')
    return [
        Operation('inputs.volume_fractions.get', 'inputs', get, (target,), result='object', errors=errors,
                  description='{target, names, values}: the secondary-material volume fractions',
                  source=__name__),
        Operation('inputs.volume_fractions.set', 'inputs', set_,
                  (target, Param('values', 'object', description='{material id: fraction}; materials '
                                 'left out keep the value the window shows')),
                  result='object', errors=errors + ('persistence_failed',), writes=True,
                  transaction='command',
                  description='write volume fractions (each in [0, 1], sum at most 1) in one transaction',
                  source=__name__),
    ]


__all__ = ['SUBPATH', 'MESSAGES', 'fraction_path', 'stored_fraction', 'read', 'refusal', 'plan',
           'operations']


# FF-0303 (2026-11-19): a text that is not a finite number raised ValueError (float's own) out of
# refusal(), so the boundary and initialization windows' validate() let it escape their save
# with no message.  It is now a refusal like the others: code 'not_a_number' with the material,
# before any range rule (nan and inf pass every range test).
MESSAGES['not_a_number'] = 'Volume fraction must be a number'


def _refusal_with_numbers(values: dict) -> Optional[dict]:
    for mid, text in values.items():
        try:
            if math.isfinite(float(text)):
                continue
        except (TypeError, ValueError):
            pass
        return {'code': 'not_a_number', 'mid': mid}
    return _refusal_with_numbers.__wrapped__(values)


_refusal_with_numbers.__wrapped__ = refusal
refusal = _refusal_with_numbers


# ------------------------------------------------------- BND2 (local API review G-S2, 2026-11-19; module tail)
# inputs.volume_fractions.set writes the setup the running solver works on (boundary.fields.set delegates its group here),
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
