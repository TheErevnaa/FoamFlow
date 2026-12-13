# -*- coding: utf-8 -*-
"""``fields.*``: read and write registered fields by id.

``fields.set`` writes every value of one call in one transaction: if any
field is refused, nothing is written and every refusal is listed (as the
window's own writer does), each with the store's text. A field marked
``refused_while_solver_runs`` refuses a *change* while the solver runs;
writing the value already stored is allowed, because the window saves a page
on every page change, also while the solver runs.

``fields.validate`` is the dry run: an xpath field is written inside a
transaction that is then cancelled (the store restores its tree); a service
field asks its own validator.
"""
from __future__ import annotations

from typing import Optional

from .. import fields as F
from .. import run_state
from ..errors import (Busy, CommandError, FieldError, NotApplicable, ValidationFailed, field_refusal,
                      from_exception, is_store_refusal, store_message)
from ..operations import Operation, Param
from ..transaction import require_case


def _field_errors(fid: str, exc: BaseException) -> list:
    """The FieldErrors for one field's failure, or raise when it is not a refusal."""
    if isinstance(exc, ValidationFailed):
        return [e if e.get('field') else FieldError(fid, e['code'], e['message']) for e in exc.errors]
    if isinstance(exc, NotApplicable):
        return [FieldError(fid, 'not_applicable', exc.message)]
    if isinstance(exc, CommandError):
        raise exc
    if is_store_refusal(exc):
        return [field_refusal(fid, exc)]
    from foamflow.services.results_api.errors import ResultsApiError
    if isinstance(exc, ResultsApiError):
        mapped = from_exception(exc, field=fid)
        if isinstance(mapped, ValidationFailed):
            return [FieldError(fid, e['code'], e['message'], path=e.get('field', ''))
                    for e in mapped.errors] or [FieldError(fid, 'schema_refused', mapped.message)]
        if mapped.code == 'not_applicable':
            return [FieldError(fid, 'not_applicable', mapped.message)]
        raise mapped
    if isinstance(exc, (ValueError, LookupError)):
        return [FieldError(fid, 'schema_refused', store_message(exc), cause=exc)]
    raise exc


def _lookup(registry, values: dict) -> list:
    out, errors = [], []
    for fid in values:
        f = registry.fields.get(fid)
        if f is None:
            errors.append(FieldError(fid, 'unknown_field', f'no field {fid!r}'))
        else:
            out.append(f)
    if errors:
        raise ValidationFailed(errors=errors)
    return out


def _solver_gate(db, items: list, params: dict, values: dict) -> None:
    gated = [f for f in items if f.refused_while_solver_runs]
    if not gated or not run_state.solver_busy():
        return
    changed = []
    for f in gated:
        try:
            now = F.read(f, db, params)
            same = (values[f.id] == now if f.reader is not None
                    else F.to_text(f, values[f.id]) == F.to_text(f, now))
        except Exception:                      # noqa: BLE001 - unknown counts as a change
            same = False
        if not same:
            changed.append(f.id)
    if changed:
        raise Busy('the solver is running', reason='solver_running', fields=changed)


def operations(registry) -> list:
    def describe(field: str) -> dict:
        return registry.field(field).describe()

    def get(field: str, params: Optional[dict] = None) -> dict:
        f = registry.field(field)
        params = dict(params or {})
        db = require_case()
        reason = F.applicability(f, db, params)
        value = None if reason else F.read(f, db, params)
        return {'field': field, 'params': params, 'value': value, 'applicable': not reason,
                'reason': reason or ''}

    def set_(values: dict, params: Optional[dict] = None, labels: Optional[dict] = None) -> dict:
        from foamflow.coredb import coredb
        params = dict(params or {})
        labels = dict(labels or {})
        items = _lookup(registry, values)
        db = coredb.CoreDB()
        _solver_gate(db, items, params, values)
        errors = []
        for f in items:
            try:
                F.write(f, db, params, values[f.id], labels.get(f.id))
            except Exception as exc:          # noqa: BLE001 - every refusal is collected
                errors.extend(_field_errors(f.id, exc))
        if errors:
            raise ValidationFailed(errors=errors)
        return {'written': [f.id for f in items]}

    def validate(values: dict, params: Optional[dict] = None) -> dict:
        from foamflow.coredb import coredb
        params = dict(params or {})
        items = _lookup(registry, values)
        db = require_case()
        errors = []
        with db:
            for f in items:
                try:
                    if f.writer is not None:
                        reason = F.applicability(f, db, params)
                        errors.extend([FieldError(f.id, 'not_applicable', reason)] if reason
                                      else f.validator(db, params, values[f.id]))
                    else:
                        F.write(f, db, params, values[f.id])
                except Exception as exc:      # noqa: BLE001
                    errors.extend(_field_errors(f.id, exc))
            raise coredb.Cancel()             # the dry run never keeps a write
        return {'ok': not errors, 'errors': [dict(e) for e in errors]}

    field_p = Param('field', 'string', description='a field id')
    params_p = Param('params', 'object', required=False, nullable=True,
                     description='values of the braces in the field ids, for example {"bcid": "3"}')
    values_p = Param('values', 'object', description='{field id: value}')
    common = ('validation_failed', 'not_found', 'not_applicable', 'no_case', 'internal_error')
    return [
        Operation('fields.describe', 'fields', describe, (field_p,), result='object', errors=('not_found',),
                  description='the catalogue entry of one field', needs_case=False),
        Operation('fields.get', 'fields', get, (field_p, params_p), result='object', errors=common,
                  description='{field, params, value, applicable, reason}'),
        Operation('fields.set', 'fields', set_,
                  (values_p, params_p, Param('labels', 'object', required=False, nullable=True,
                                             description='{field id: name used in refusal messages}')),
                  result='object', errors=common + ('busy', 'persistence_failed'), writes=True,
                  transaction='command', description='write fields in one transaction; all or nothing'),
        Operation('fields.validate', 'fields', validate, (values_p, params_p), result='object',
                  errors=common, description='dry run of fields.set: {ok, errors}'),
    ]


__all__ = ['operations']
