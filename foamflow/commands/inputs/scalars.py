# -*- coding: utf-8 -*-
"""User-defined scalars of one boundary, initial values or section.

Rule (FA-A44-2): a value is written when it was edited, or when its text,
stripped, differs from the stored value (a value filled in by the program is
not marked edited). An absent row counts as different.
"""
from __future__ import annotations

from typing import Optional

from . import _steps
from ._targets import TARGET_DESCRIPTION, resolve

SUBPATH = '/userDefinedScalars'


def value_path(xpath: str, scalar_id) -> str:
    return f'{xpath}/scalar[scalarID="{scalar_id}"]/value'


def stored_value(db, xpath: str, scalar_id) -> Optional[str]:
    """The stored text, stripped, or None when there is no row."""
    try:
        return (db.getValue(value_path(xpath, scalar_id)) or '').strip()
    except Exception:  # noqa: BLE001 -- no stored row yet: the editor value is new
        return None


def read(db, xpath: str, scalar_ids) -> dict:
    """{scalar id: stored text} as the window shows it on open."""
    return {sid: db.getValue(value_path(xpath, sid)) for sid in scalar_ids}


def plan(xpath: str, rows: list, stored: dict) -> list:
    """The steps for ``rows`` (``[{'id', 'name', 'text', 'modified'}]``);
    ``stored`` is {id: stripped stored text or None}."""
    steps = []
    for row in rows:
        if row['modified'] or row['text'].strip() != stored.get(row['id']):
            steps.append(_steps.setValue(value_path(xpath, row['id']), row['text'], row['name']))
    return steps


def refusals(values: dict, names: dict) -> list:
    """Field refusals for {id: text}: empty or not a number."""
    from ..errors import FieldError
    out = []
    for sid, text in values.items():
        label = names.get(sid, str(sid))
        if not str(text).strip():
            out.append(FieldError(f'values.{sid}', 'empty', f'{label} needs a value'))
            continue
        try:
            float(text)
        except ValueError:
            out.append(FieldError(f'values.{sid}', 'not_a_number', f'{label} must be a number'))
    return out


def _context(db, target):
    from ..errors import NotApplicable
    where = resolve(db, target)
    scalars = db.getUserDefinedScalarsInRegion(where['region'])
    if not scalars:
        raise NotApplicable('the region has no user-defined scalars', field='target')
    xpath = where['xpath'] + SUBPATH
    if not db.exists(xpath):
        raise NotApplicable('this target holds no user-defined scalars', field='target')
    return xpath, {str(sid): name for sid, name in scalars}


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
    errors = [FieldError(f'values.{k}', 'unknown_field', f'no user-defined scalar {k!r} here')
              for k in values if k not in names]
    errors += [FieldError(f'values.{k}', 'wrong_type', 'a value is a number or its text')
               for k, v in values.items() if k in names and (isinstance(v, bool) or not isinstance(v, (int, float, str)))]
    if errors:
        raise ValidationFailed(errors=errors)
    texts = {k: v if isinstance(v, str) else str(v) for k, v in values.items()}
    errors = refusals(texts, names)
    if errors:
        raise ValidationFailed(errors=errors)
    rows = [{'id': k, 'name': names[k], 'text': t, 'modified': True} for k, t in texts.items()]
    steps = plan(xpath, rows, {k: stored_value(db, xpath, k) for k in texts})
    _steps.apply_in_command(db, steps)
    return {'target': target, 'written': [s['xpath'] for s in steps]}


def operations() -> list:
    from ..operations import Operation, Param
    target = Param('target', 'object', description=TARGET_DESCRIPTION)
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')
    return [
        Operation('inputs.scalars.get', 'inputs', get, (target,), result='object', errors=errors,
                  description='{target, names, values}: the user-defined scalars of a boundary, '
                              'initial values or section', source=__name__),
        Operation('inputs.scalars.set', 'inputs', set_,
                  (target, Param('values', 'object', description='{scalar id: number or text}; '
                                 'scalars left out keep their value')),
                  result='object', errors=errors + ('persistence_failed',), writes=True,
                  transaction='command', description='write user-defined scalar values in one transaction',
                  source=__name__),
    ]


__all__ = ['SUBPATH', 'value_path', 'stored_value', 'read', 'plan', 'refusals', 'operations']


# FF-0305 (2026-11-19): an initial value written here kept the disabled="true" a former model
# change gave it (initialization_db.ScalarObserver); the initial values always set every field,
# so a written initial value is also marked enabled.  Sections are not touched: there the
# attribute is the section's own "this section sets it" tick (section_rules).  Re-bound here so
# the register-cited lines above stay where they are (FF-H712); the former plan is
# plan.__wrapped__.
def _initial_value_disabled(xpath: str, scalar_id) -> bool:
    if '/initialization/initialValues/' not in xpath + '/':
        return False
    try:
        from foamflow.coredb import coredb
        return coredb.CoreDB().getAttribute(value_path(xpath, scalar_id), 'disabled') != 'false'
    except Exception:  # noqa: BLE001 -- no stored row (or no open case): nothing to enable
        return False


def _plan_enabling_initial_values(xpath: str, rows: list, stored: dict) -> list:
    steps = []
    for s in _plan_enabling_initial_values.__wrapped__(xpath, rows, stored):
        steps.append(s)
        row = next((r for r in rows if value_path(xpath, r['id']) == s['xpath']), None)
        if row is not None and _initial_value_disabled(xpath, row['id']):
            steps.append(_steps.set_attribute(s['xpath'], 'disabled', 'false'))
    return steps


_plan_enabling_initial_values.__wrapped__ = plan
plan = _plan_enabling_initial_values


# ------------------------------------------------------- BND2 (local API review G-S2, 2026-11-19; module tail)
# inputs.scalars.set writes the setup the running solver works on (boundary.fields.set delegates its group here),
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
