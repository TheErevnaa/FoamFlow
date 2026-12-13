# -*- coding: utf-8 -*-
"""``boundary.window.save``: a boundary window's save, run as an operation.

Every boundary type dialog and the widgets it embeds save through the rules
of this family: the rule builds the ordered store steps (``_bsteps``) from
the window's values and the window applies them, either in a transaction of
their own (``_bsteps.apply_now``) or in the host's open transaction
(``_bsteps.apply_to_db``). Both helpers hand the steps to this operation
whenever a project is open, so a window's change runs through the session
like any other command: ``operation.started`` / ``operation.finished`` and
``store.changed`` are published, the transaction layer watches for silent
rollbacks, and ``no_case`` is the session's own check.

The window keeps what it showed before: a refusal raised by a step (a store
refusal, a rule's ``ValueError``, a missing element's ``LookupError``) comes
back to the window as the same exception it raised when the window applied
the steps itself, so the window's own message is unchanged. In the host's
transaction the refusal also marks the host's transaction, as the step would
have done had it run there, so the host's other writes roll back with it.

The steps stay confined to boundary conditions: every step that names an
address names one under ``/boundaryConditions/boundaryCondition`` (or the
case-wide atmospheric boundary layer block the ABL inlet dialog saves,
``/general/atmosphericBoundaryLayer``); the
document check (``validate``), a fan curve (``fan_curve``, by bcid) and a
window's batch writer (``writer``: an in-process object, never sent over the
local API) name none.

Not routed (the steps applied directly, as before): no project open, a
store that is not the open project's, or a call made while a command already
runs (the steps are then part of that command's transaction).
"""
from __future__ import annotations

import contextvars

from . import _bsteps

OP_ID = 'boundary.window.save'
STEP_OPS = ('set', 'add', 'remove', 'set_attribute', 'replace', 'place', 'validate', 'fan_curve', 'writer')
_NO_ADDRESS = ('validate', 'fan_curve', 'writer')
_SCOPE = '/boundaryConditions/boundaryCondition'
ABL = '/general/atmosphericBoundaryLayer'      # case-wide, saved by the ABL inlet dialog

# (exception the steps raised, the transaction's lastError at that moment) of the latest failed save
_FAILED: contextvars.ContextVar = contextvars.ContextVar('foamflow_boundary_window_failed', default=None)


def _in_scope(xpath: str) -> bool:
    return _SCOPE in xpath or xpath == ABL or xpath.startswith(ABL + '/')


def _check(steps) -> None:
    from ..errors import FieldError, ValidationFailed
    errors = []
    for i, s in enumerate(steps):
        key = f'steps.{i}'
        if not isinstance(s, dict) or s.get('op') not in STEP_OPS:
            errors.append(FieldError(key, 'not_a_choice', f'a step is an object whose op is one of {list(STEP_OPS)}',
                                     choices=list(STEP_OPS)))
            continue
        op = s['op']
        if op == 'writer':
            # an in-process batch writer (a CoreDBWriter or a window's own with the same method)
            w = s.get('writer')
            if isinstance(w, (dict, list, tuple, str, int, float, bool)) or not callable(getattr(w, 'updateInDB', None)):
                errors.append(FieldError(key, 'wrong_type', "a writer step carries a window's batch writer"))
        elif op == 'fan_curve':
            if not str(s.get('bcid', '')).isdigit() or not isinstance(s.get('rows'), (list, tuple)):
                errors.append(FieldError(key, 'wrong_type', 'a fan curve step names a bcid and its rows'))
        elif op not in _NO_ADDRESS and not _in_scope(str(s.get('xpath', ''))):
            errors.append(FieldError(key, 'not_a_choice', f'a step addresses a boundary condition ({_SCOPE}) or {ABL}', reason='out_of_scope'))
    if errors:
        raise ValidationFailed(errors=errors)


def op_save(steps) -> dict:
    from ..errors import CommandError
    from ..transaction import require_case
    db = require_case()
    _check(steps)
    try:
        _bsteps.apply_in_command(db, steps)
    except Exception as exc:                         # noqa: BLE001 - kept for the window, then raised on
        orig = exc.__cause__ if isinstance(exc, CommandError) and exc.__cause__ is not None else exc
        _FAILED.set((orig, db._lastError))
        raise
    return {'steps': len(steps)}


def routable(db) -> bool:
    """A project is open, ``db`` (when given) is its store, and no command runs."""
    from foamflow.coredb import coredb
    from ..session import session
    if not coredb.loaded():
        return False
    if db is not None and db is not coredb.CoreDB():
        return False
    return session().depth == 0


def save(db, steps) -> None:
    """The window's save of ``steps``: through ``boundary.window.save`` when
    routable, else applied directly. ``db``: the host's open transaction, or
    None for a transaction of their own."""
    from ..errors import CommandError
    from ..session import session
    if not routable(db):
        if db is None:
            from foamflow.coredb import coredb
            with coredb.CoreDB() as own:
                _bsteps.apply_steps(own, steps)
        else:
            _bsteps.apply_steps(db, steps)
        return
    token = _FAILED.set(None)
    try:
        session().call(OP_ID, {'steps': list(steps)}, raw=True)
    except CommandError as err:
        failed = _FAILED.get()
        if failed is not None:
            orig, last = failed
            if db is not None and last is not None:
                db._lastError = last                 # the host's transaction rolls back, as before
            raise orig from None
        reason = dict(getattr(err, 'details', None) or {}).get('reason')
        if err.code == 'persistence_failed' and reason in ('cancelled', 'rolled_back', 'store_refused'):
            # a silent rollback inside the steps: silent before as well
            if db is not None:
                if reason == 'cancelled':
                    from foamflow.coredb import coredb
                    raise coredb.Cancel() from None
                db.markRollbackOnly()
            return
        raise
    finally:
        _FAILED.reset(token)


def operations() -> list:
    from ..operations import Operation, Param
    step_schema = {'type': 'object', 'required': ['op'], 'properties': {
        'op': {'type': 'string', 'enum': list(STEP_OPS)}, 'xpath': {'type': 'string'},
        'value': {'type': 'string'}, 'xml': {'type': 'string'}, 'name': {'type': 'string'},
        'label': {'type': ['string', 'null']}, 'note': {'type': ['string', 'null']},
        'tolerate': {'type': 'boolean'}, 'bare': {'type': 'boolean'}, 'bcid': {'type': 'string'},
        'rows': {'type': 'array'}}}
    return [
        Operation(OP_ID, 'boundary', op_save,
                  (Param('steps', 'array', schema={'type': 'array', 'items': step_schema},
                         description='the ordered store steps a boundary window saves (the rules of '
                                     'foamflow.commands.boundary build them); each addresses a boundary '
                                     'condition'),),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed', 'busy'),
                  reads=True, writes=True, transaction='command', refused_while_solver_runs=True,
                  result_schema={'type': 'object', 'properties': {'steps': {'type': 'integer'}}},
                  description="a boundary window's save: its ordered store steps in one command transaction "
                              '(the type dialogs and the groups they embed)',
                  source='foamflow.commands.boundary._bsteps'),
    ]


__all__ = ['OP_ID', 'STEP_OPS', 'op_save', 'routable', 'save', 'operations']


# FF-0269: the operation is refused while the solver runs (busy, solver_running).
# The window's save is the same operation; its refusal reaches the window as a
# store refusal (a ValueException that is also a ValueError), which every
# boundary dialog's save handler already shows in its message box.
BUSY_TEXT = 'Stop the calculation before changing boundary conditions.'
_save_routed = save


def save(db, steps) -> None:                                   # noqa: F811 - wraps the save above
    from ..errors import CommandError
    try:
        _save_routed(db, steps)
    except CommandError as err:
        if err.code != 'busy':
            raise
        from foamflow.coredb.libdb import RefusedValue
        if db is not None:
            db.markRollbackOnly()                    # the host's other writes roll back with it
        raise RefusedValue(BUSY_TEXT, '', None) from None


save.__wrapped__ = _save_routed


def refusal_text(err) -> str:
    """The text a window shows for a refusal of the operation it called (the
    first refused field's message, as the command answers it)."""
    if getattr(err, 'code', None) == 'busy':
        return BUSY_TEXT
    errors = getattr(err, 'errors', None) or dict(getattr(err, 'details', None) or {}).get('errors') or []
    if errors and errors[0].get('message'):
        return str(errors[0]['message'])
    return str(getattr(err, 'message', '') or err)


# ------------------------------------------------------- BND2 (local API review G-S2, 2026-11-19; module tail)
# A 'writer' step carries a window's batch writer object: it exists only in process, so the operation
# no longer declares it to an API client (the step schema's op enum lists the store steps a client can
# send). The window still hands its own writer in (_check keeps accepting a callable writer in
# process); a client that sends op 'writer' is told what to send instead.
PUBLIC_STEP_OPS = tuple(o for o in STEP_OPS if o != 'writer')
_check_with_writer_listed = _check


def _check(steps) -> None:                                     # noqa: F811 - wraps the check above
    from ..errors import FieldError, ValidationFailed
    errors = []
    for i, s in enumerate(steps):
        if isinstance(s, dict) and s.get('op') == 'writer' and not callable(getattr(s.get('writer'), 'updateInDB',
                                                                                    None)):
            errors.append(FieldError(f'steps.{i}', 'not_a_choice',
                                     "'writer' is an in-process step (a window's batch writer object); send "
                                     f'the store steps themselves, op one of {list(PUBLIC_STEP_OPS)}',
                                     choices=list(PUBLIC_STEP_OPS)))
        elif not isinstance(s, dict) or s.get('op') not in STEP_OPS:
            errors.append(FieldError(f'steps.{i}', 'not_a_choice',
                                     f'a step is an object whose op is one of {list(PUBLIC_STEP_OPS)}',
                                     choices=list(PUBLIC_STEP_OPS)))
    if errors:
        raise ValidationFailed(errors=errors)
    _check_with_writer_listed(steps)


_check.__wrapped__ = _check_with_writer_listed
_operations_listing_writer = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import copy
    import dataclasses
    out = []
    for op in _operations_listing_writer():
        if op.id == OP_ID:
            params = []
            for p in op.params:
                if p.name == 'steps' and p.schema:
                    schema = copy.deepcopy(p.schema)
                    schema['items']['properties']['op']['enum'] = list(PUBLIC_STEP_OPS)
                    schema['items']['properties'].pop('writer', None)
                    p = dataclasses.replace(p, schema=schema)
                params.append(p)
            op = dataclasses.replace(op, params=tuple(params))
        out.append(op)
    return out


operations.__wrapped__ = _operations_listing_writer
__all__ = __all__ + ['PUBLIC_STEP_OPS']


# T9-O2 (step O): boundary.window.save refuses at save what the writers of the pressure, temperature and k fields
# refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

op_save = _carries('boundary.window.save', 'U-O2-PRESSURE-FIELD', 'U-O2-QR-FIELD', 'U-O2-TURBULENT-INTENSITY')(op_save)
