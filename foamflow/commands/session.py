# -*- coding: utf-8 -*-
"""The session: the one entry point that runs a command.

    from foamflow.commands import session
    session().execute('fields.get', {'field': 'reference.area'})
    # -> {'ok': True, 'op': 'fields.get', 'result': {...}}
    session().call('fields.get', {'field': 'reference.area'})   # result, or raises CommandError

Threading: a command runs on the calling thread, which must be the GUI thread
(the store and the case writers are not thread-safe). The session serialises
nothing itself: the caller that hands work over from another thread (the
local API's server) holds one lock so calls arrive one at a time. A command
may call another command (re-entrant); the inner one runs inside the outer
one's transaction.

For each command the session, in this order:

1. finds the operation (``not_found``); ``needs_case``: ``no_case`` when no
   project is open (FF-0292: checked before the parameters are looked at);
2. checks the parameters against its schema (``validation_failed``, every problem listed);
3. ``refused_while_solver_runs``: ``busy`` (reason ``solver_running``);
4. ``destructive``: ``confirm_required`` unless ``confirm`` is ``True``;
5. runs the function -- inside one store transaction with rollback detection
   when ``transaction == 'command'`` (``transaction.py``);
6. a ``long_running`` operation's coroutine or Results ``Job`` becomes a
   session job: ``execute``/``call`` answer at once with ``{'job_id', ...}``,
   ``call_async`` awaits the final result;
7. maps any failure onto the taxonomy (``errors.from_exception``) and emits
   ``operation.started`` / ``operation.finished`` (and ``store.changed``
   after a write) on the event publisher.
"""
from __future__ import annotations

import asyncio
import contextvars
import inspect
import itertools
import logging
import time
import warnings
from typing import Optional

from . import run_state
from ._json import to_jsonable
from .errors import (Busy, Cancelled, CommandError, ConfirmRequired, NoCase, PreconditionFailed,
                     from_exception)
from .events import Publisher, publisher
from .transaction import command_transaction

logger = logging.getLogger(__name__)

_job_ids = itertools.count(1)
_current: contextvars.ContextVar = contextvars.ContextVar('foamflow_command_session', default=None)
# FF-0864: the operation id a top-level Session.execute is running (None otherwise).
_execute_entry: contextvars.ContextVar = contextvars.ContextVar('foamflow_execute_entry', default=None)


class JobHandle:
    """A long-running command the session started."""

    def __init__(self, op_id: str, source=None):
        self.id = f'cmdjob-{next(_job_ids)}'
        self.op_id = op_id
        self.state = 'running'
        self.result = None
        self.raw = None
        self.error: Optional[CommandError] = None
        self._source = source            # a Results Job, when the layer made one
        self._task: Optional[asyncio.Task] = None

    def describe(self) -> dict:
        out = {'job_id': self.id, 'op': self.op_id, 'state': self.state}
        if self._source is not None:
            out['source_job'] = getattr(self._source, 'id', None)
            out['progress'] = getattr(self._source, 'progress', None)
            out['note'] = getattr(self._source, 'note', '')
        if self.state == 'done':
            out['result'] = self.result
        if self.error is not None:
            out['error'] = self.error.to_json()
        return out

    def done(self) -> bool:
        return self.state != 'running'

    def cancel(self) -> None:
        if self.done():
            return
        if self._source is not None:
            self._source.cancel()
        elif self._task is not None:
            self._task.cancel()


def _loop():
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        pass
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', DeprecationWarning)
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            return None
    return None if loop.is_closed() else loop


def _is_results_job(value) -> bool:
    return type(value).__name__ == 'Job' and hasattr(value, 'result') and hasattr(value, 'cancel')


class Session:
    def __init__(self, registry=None, events: Optional[Publisher] = None):
        self._registry = registry
        self.events = events or publisher()
        self.jobs: dict = {}
        self._stack: list = []

    @property
    def registry(self):
        if self._registry is None:
            from .registry import default_registry
            self._registry = default_registry()
        return self._registry

    @property
    def depth(self) -> int:
        return len(self._stack)

    # ------------------------------------------------------------------ entry points
    def call(self, op_id: str, params: Optional[dict] = None, *, raw: bool = False):
        """Run ``op_id``; returns its JSON-able result (the Python object with
        ``raw=True``) or raises a ``CommandError``."""
        return self._run(op_id, params, raw=raw, wait=False)

    def execute(self, op_id: str, params: Optional[dict] = None) -> dict:
        """Run ``op_id``; never raises a command error. Returns
        ``{'ok': True, 'op', 'result'}`` or ``{'ok': False, 'op', 'error'}``.
        A long-running operation answers with its job (FF-0864: also the
        Results-surfaces ones, which a synchronous ``call`` refuses)."""
        token = _execute_entry.set(op_id)
        try:
            return {'ok': True, 'op': op_id, 'result': self.call(op_id, params)}
        except CommandError as exc:
            return {'ok': False, 'op': op_id, 'error': exc.to_json()}
        finally:
            _execute_entry.reset(token)

    async def call_async(self, op_id: str, params: Optional[dict] = None, *, raw: bool = False):
        """As :meth:`call`, but a long-running operation is awaited to its end."""
        return await self._run(op_id, params, raw=raw, wait=True)

    async def execute_async(self, op_id: str, params: Optional[dict] = None) -> dict:
        try:
            return {'ok': True, 'op': op_id, 'result': await self.call_async(op_id, params)}
        except CommandError as exc:
            return {'ok': False, 'op': op_id, 'error': exc.to_json()}

    # ------------------------------------------------------------------ the run
    def _prepare(self, op_id: str, params: Optional[dict]):
        op = self.registry.operation(op_id)
        params = dict(params or {})
        confirm = params.get('confirm') is True
        kwargs = op.bind(params)
        if op.needs_case:
            from foamflow.coredb import coredb
            if not coredb.loaded():
                raise NoCase('no project is open', operation=op_id)
        if op.refused_while_solver_runs and run_state.solver_busy():
            raise Busy(busy_text(op_id), reason='solver_running', operation=op_id)
        if op.destructive and not confirm:
            raise ConfirmRequired(f'{op_id} changes or removes data: call it again with confirm=true',
                                  operation=op_id, plan_op=op.plan_op)
        return op, kwargs

    def _invoke(self, op, kwargs: dict):
        token = _current.set(self)
        try:
            return self._invoke_in(op, kwargs)
        finally:
            _current.reset(token)

    def _invoke_in(self, op, kwargs: dict):
        nested = 0
        if op.transaction == 'command':
            with command_transaction() as tx:
                value = op.fn(**kwargs)
                if inspect.isawaitable(value):
                    raise PreconditionFailed(f'{op.id} returned a coroutine inside a transaction',
                                             reason='async_in_transaction')
            nested = tx.nested_rollbacks
        else:
            value = op.fn(**kwargs)
        return value, nested

    def _run(self, op_id, params, *, raw: bool, wait: bool):
        started = time.perf_counter()
        self._stack.append(op_id)
        depth = len(self._stack)
        mark = _store_mark()
        self.events.emit('operation.started', op=op_id, depth=depth)
        op = None
        try:
            op, kwargs = self._prepare(op_id, params)
            value, nested = self._invoke(op, kwargs)
        except BaseException as exc:
            self._stack.pop()
            if not isinstance(exc, Exception):
                raise
            err = from_exception(exc)
            self._finished(op_id, depth, started, err)
            if wait:
                return self._raise_async(err, exc)
            raise err from (None if err is exc else exc)

        long_running = op.long_running and (inspect.isawaitable(value) or _is_results_job(value))
        if not long_running and wait and inspect.isawaitable(value):
            # call_async of an async operation that is not long_running: awaited here, like a
            # long-running one, with no job (core gap 13).
            self._stack.pop()
            return self._await(op, value, depth, started, raw, mark)
        if not long_running:
            self._stack.pop()
            self._finished(op_id, depth, started, None, writes=_store_written(op.writes, mark), nested=nested,
                           mesh=op.changes_mesh)
            out = value if raw else to_jsonable(value)
            if wait:
                return self._value_async(out)
            return out

        self._stack.pop()
        if wait:
            return self._await(op, value, depth, started, raw, mark)
        handle = self._start_job(op, value, mark)
        self._finished(op_id, depth, started, None, job_id=handle.id)
        # FF-0275: a raw (in-process) caller gets the layer's own Results Job, which the session job follows.
        return (handle._source if handle._source is not None else handle) if raw else handle.describe()

    def _finished(self, op_id, depth, started, err, *, writes=False, nested=0, job_id=None, mesh=False):
        data = {'op': op_id, 'depth': depth, 'ok': err is None,
                'duration_ms': round((time.perf_counter() - started) * 1000.0, 3)}
        if err is not None:
            data['code'] = err.code
        if nested:
            data['nested_rollbacks'] = nested
        if job_id:
            data['job_id'] = job_id
        self.events.emit('operation.finished', **data)
        if err is None and writes:
            self.events.emit('store.changed', op=op_id)
        if err is None and mesh:
            self.events.emit('mesh.changed', op=op_id)

    # -- async helpers (``call_async`` awaits whatever _run returns)
    @staticmethod
    async def _value_async(value):
        return value

    @staticmethod
    async def _raise_async(err, exc):
        raise err from (None if err is exc else exc)

    async def _await(self, op, value, depth, started, raw, mark=None):
        try:
            result = await (value.result() if _is_results_job(value) else value)
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError):
                err = Cancelled(f'{op.id} was cancelled', operation=op.id)
            elif isinstance(exc, Exception):
                err = from_exception(exc)
            else:
                raise
            self._finished(op.id, depth, started, err)
            raise err from exc
        self._finished(op.id, depth, started, None, writes=_store_written(op.writes, mark), mesh=op.changes_mesh)
        return result if raw else to_jsonable(result)

    # -- jobs
    def _start_job(self, op, value, mark=None) -> JobHandle:
        loop = _loop()
        source = value if _is_results_job(value) else None
        if loop is None:
            if inspect.iscoroutine(value):
                value.close()
            raise PreconditionFailed(f'{op.id} needs the event loop of the window', reason='no_event_loop')
        handle = JobHandle(op.id, source)
        awaitable = value.result() if source is not None else value
        # Held by the task registry until done; _job_body records every failure on
        # the handle, so the registry reports nothing (report=False).
        from foamflow.core_utils import tasks
        handle._task = tasks.spawn(self._job_body(handle, op, awaitable, mark), loop=loop,
                                   name=f'job {op.id}', report=False)
        self.jobs[handle.id] = handle
        self.events.emit('job.started', job_id=handle.id, op=op.id)
        return handle

    async def _job_body(self, handle: JobHandle, op, awaitable, mark=None):
        try:
            value = await awaitable
            handle.raw = value
            handle.result = to_jsonable(value)
            handle.state = 'done'
        except asyncio.CancelledError:
            handle.error = Cancelled(f'{op.id} was cancelled', operation=op.id)
            handle.state = 'cancelled'
        except Exception as exc:                 # noqa: BLE001 - recorded on the handle
            handle.error = from_exception(exc)
            handle.state = 'cancelled' if handle.error.code == 'cancelled' else 'failed'
        finally:
            self.events.emit('job.finished', job_id=handle.id, op=op.id, state=handle.state)
            if handle.state == 'done' and _store_written(op.writes, mark):
                self.events.emit('store.changed', op=op.id, job_id=handle.id)
            if handle.state == 'done' and op.changes_mesh:
                self.events.emit('mesh.changed', op=op.id, job_id=handle.id)

    def job(self, job_id: str) -> JobHandle:
        from .errors import NotFound
        try:
            return self.jobs[job_id]
        except KeyError:
            raise NotFound(f'no job {job_id!r}', reason='unknown_job', job_id=job_id) from None


_session: Optional[Session] = None


def session() -> Session:
    global _session
    if _session is None:
        _session = Session()
    return _session


def current() -> Session:
    """The session running the current command (the default one outside a command)."""
    return _current.get() or session()


# FF-0266: store.changed follows the store, not the writes flag. ``_store_mark`` is taken when
# a command starts; ``_store_written`` tells, when it (or its job) ends, whether the project
# store changed: its change count moved (a rolled-back transaction puts it back), or a
# project was opened, closed or replaced. A write elsewhere (application settings, an
# export file, the case folder) emits no store.changed. With no project open before and
# after there is no store to measure: the event then follows the writes flag, as before.
_NO_STORE = object()


def _store_mark():
    try:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return _NO_STORE
        db = coredb.CoreDB()
        return (db, db.configCount)
    except Exception:                    # noqa: BLE001 - no store to measure
        return None


def _store_written(writes: bool, mark) -> bool:
    if not writes:
        return False
    now = _store_mark()
    if mark is None or now is None:      # could not measure: the flag decides
        return True
    if mark is _NO_STORE and now is _NO_STORE:
        return True
    if mark is _NO_STORE or now is _NO_STORE:
        return True                      # a project was opened or closed
    return mark[0] is not now[0] or mark[1] != now[1]


__all__ = ['Session', 'JobHandle', 'session', 'current']


# FF-0292 (owner's decision 2026-11-18): "no case open" is checked FIRST. A call
# without a project answers ``no_case`` whatever its parameters are, never a
# parameter error. Wrapped here, at the tail, so no line above moves; the
# no_case check inside ``_prepare`` stays and no longer fires for a missing case
# (the project cannot close between the two checks: one thread runs a command).
_prepare_params_first = Session._prepare


def _prepare_case_first(self, op_id: str, params: Optional[dict]):
    op = self.registry.operation(op_id)
    if op.needs_case:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            raise NoCase('no project is open', operation=op_id)
    return _prepare_params_first(self, op_id, params)


_prepare_case_first.__wrapped__ = _prepare_params_first
Session._prepare = _prepare_case_first


# FF-0293 (owner's decision 2026-11-18): a synchronous ``call`` / ``execute`` cannot
# run an asynchronous operation that is not ``long_running`` (it would only return
# the coroutine unrun). The contract is kept and the refusal made plain:
# ``precondition_failed`` with reason ``start_as_job`` (START_AS_JOB), saying the
# operation is long-running and must be started as a job with ``call_async``.
# Checked before the function runs when it is a coroutine function; a coroutine
# returned by a plain function is closed unrun and refused the same way. An
# awaitable the window already started (a task or future) is not refused: its work
# runs whatever the caller does (recorded as an owner question).
START_AS_JOB = 'start_as_job'
_sync_call: contextvars.ContextVar = contextvars.ContextVar('foamflow_sync_call', default=False)


def start_as_job_error(op_id: str) -> PreconditionFailed:
    return PreconditionFailed(
        f'{op_id} is a long-running operation: start it as a job with call_async '
        '(a synchronous call or execute cannot run it)',
        reason=START_AS_JOB, operation=op_id)


def _is_async_fn(fn) -> bool:
    while fn is not None:
        if inspect.iscoroutinefunction(fn):
            return True
        fn = getattr(fn, '__wrapped__', None)
    return False


_run_any = Session._run
_invoke_any = Session._invoke


def _run_marking_sync(self, op_id, params, *, raw: bool, wait: bool):
    token = _sync_call.set(not wait)
    try:
        return _run_any(self, op_id, params, raw=raw, wait=wait)
    finally:
        _sync_call.reset(token)


def _invoke_refusing_async_in_sync(self, op, kwargs: dict):
    refuse = _sync_call.get() and not op.long_running
    if refuse and _is_async_fn(op.fn):
        raise start_as_job_error(op.id)
    value, nested = _invoke_any(self, op, kwargs)
    if refuse and inspect.iscoroutine(value):
        value.close()
        raise start_as_job_error(op.id)
    return value, nested


_run_marking_sync.__wrapped__ = _run_any
_invoke_refusing_async_in_sync.__wrapped__ = _invoke_any
Session._run = _run_marking_sync
Session._invoke = _invoke_refusing_async_in_sync


# FF-0294 (owner's yes 2026-11-18): parameter aliases (foamflow/commands/aliases.py).
# A call that names an old parameter runs as if it named the new one; both named is
# refused. Checked after "no case" (FF-0292) and before the parameters are bound.
# Operation aliases need nothing here: ``registry.operation`` answers them.
_prepare_without_param_aliases = Session._prepare


def _prepare_param_aliases(self, op_id: str, params: Optional[dict]):
    from .aliases import canonical_params, param_aliases, value_aliases
    op = self.registry.operation(op_id)
    if params and (param_aliases(self.registry).get(op.id) or value_aliases(self.registry).get(op.id)):
        if op.needs_case:
            from foamflow.coredb import coredb
            if not coredb.loaded():
                raise NoCase('no project is open', operation=op_id)
        params = canonical_params(self.registry, op.id, params)
    return _prepare_without_param_aliases(self, op_id, params)


_prepare_param_aliases.__wrapped__ = _prepare_without_param_aliases
Session._prepare = _prepare_param_aliases


# FF-0294 (owner's yes 2026-11-18; decision 19): optional ``if_match`` on a write
# paired with a ``get`` (foamflow/commands/concurrency.py). Omitted or null: no
# check, as before. Given: after every other check (no case, parameters, busy,
# confirm), the paired ``get`` is read and a different etag refuses the write
# ``conflict`` (reason ``stale``, ``details.etag``) before anything runs. A paired
# ``get`` answers its ``etag`` in the ``execute`` envelope. An operation with its
# own ``if_match`` parameter keeps its own check.
_prepare_without_if_match = Session._prepare
_execute_without_etag = Session.execute
_execute_async_without_etag = Session.execute_async


def _prepare_if_match(self, op_id: str, params: Optional[dict]):
    from . import concurrency
    if not params or concurrency.IF_MATCH not in params:
        return _prepare_without_if_match(self, op_id, params)
    op = self.registry.operation(op_id)
    if concurrency.read_of(self.registry, op) is None:
        return _prepare_without_if_match(self, op_id, params)     # its own if_match, or unknown_field
    params = dict(params)
    wanted = params.pop(concurrency.IF_MATCH)
    op, kwargs = _prepare_without_if_match(self, op_id, params)
    if wanted is None:
        return op, kwargs
    if not isinstance(wanted, str):
        from .errors import FieldError, ValidationFailed
        raise ValidationFailed(errors=[FieldError(concurrency.IF_MATCH, 'wrong_type',
                                                  'if_match: expected string or null')], operation=op_id)
    from .aliases import canonical_params
    now = concurrency.current_etag(self.registry, op, canonical_params(self.registry, op.id, params))
    if now != wanted:
        from .errors import Conflict
        raise Conflict(f'{op_id}: the value changed since it was read (etag {wanted} is now {now})',
                       reason='stale', etag=now, operation=op_id)
    return op, kwargs


def _with_etag(self, op_id: str, out: dict) -> dict:
    if out.get('ok'):
        from . import concurrency
        try:
            current = self.registry.resolve(op_id)
        except Exception:                   # noqa: BLE001 - a registry without aliases
            current = op_id
        if concurrency.is_etag_read(self.registry, current) and not (
                isinstance(out.get('result'), dict) and 'job_id' in out['result']):
            out['etag'] = concurrency.read_etag(current, out['result'])
    return out


def _execute_with_etag(self, op_id: str, params: Optional[dict] = None) -> dict:
    return _with_etag(self, op_id, _execute_without_etag(self, op_id, params))


async def _execute_async_with_etag(self, op_id: str, params: Optional[dict] = None) -> dict:
    return _with_etag(self, op_id, await _execute_async_without_etag(self, op_id, params))


_prepare_if_match.__wrapped__ = _prepare_without_if_match
_execute_with_etag.__wrapped__ = _execute_without_etag
_execute_async_with_etag.__wrapped__ = _execute_async_without_etag
Session._prepare = _prepare_if_match
Session.execute = _execute_with_etag
Session.execute_async = _execute_async_with_etag


# BND2 (owner Q1, 2026-11-19): a busy refusal says why and when the change is
# accepted. ``BUSY_WHY`` holds an operation's own reason (registered by its
# module); any other operation gives the general one.
BUSY_WHY: dict = {}
BUSY_GENERAL = 'the running solver works on the case as it is set up now'


def busy_text(op_id: str) -> str:
    """``<op> is refused while the solver runs: <why>; accepted once the run stops``."""
    why = BUSY_WHY.get(op_id) or BUSY_GENERAL
    return f'{op_id} is refused while the solver runs: {why}; accepted once the run stops'


# FF-0279 (owner's answer, 2026-11-20): the Results surfaces store (ScaffoldsDB) adds,
# updates and removes a surface asynchronously (its signals are awaited). The operations
# that change it run through ``call_async`` / ``execute_async`` (rule FF-0293), or, since
# FF-0864, as a Job from a top-level synchronous ``execute`` (HTTP, local API client). A synchronous
# in-process ``call`` is refused before the operation runs, with ``precondition_failed``
# reason ``call_async_only`` naming call_async.
# tests/test_fix_g2_ff0279_scaffolds_call_async.py derives this list from the code.
CALL_ASYNC_ONLY = 'call_async_only'
SCAFFOLD_ASYNC_OPS = frozenset((
    'results.surfaces.save', 'results.surfaces.duplicate', 'results.surfaces.remove',
    'results.sections.plane_save', 'results.graphic_edit.surface_iso_set',
    'workspace.surface.add', 'workspace.surface.update', 'workspace.mesh_display.ensure',
))


def call_async_only_error(op_id: str) -> PreconditionFailed:
    return PreconditionFailed(
        f'{op_id} changes the Results surfaces, whose store (ScaffoldsDB) is asynchronous: '
        'run it with call_async (or execute_async), or with execute, which starts it as a job; '
        'a synchronous call cannot run it (FF-0293)',
        reason=CALL_ASYNC_ONLY, operation=op_id)


def _invoke_scaffolds_call_async_only(self, op, kwargs: dict):
    # FF-0864 (owner 2026-12-02): a top-level synchronous ``execute`` (the HTTP bridge,
    # a local API client) starts the Job, as for every other long_running operation; only an
    # in-process synchronous ``call`` that expects the finished result is refused.
    as_job = op.long_running and _execute_entry.get() == op.id and len(self._stack) == 1
    if _sync_call.get() and op.id in SCAFFOLD_ASYNC_OPS and not as_job:
        raise call_async_only_error(op.id)
    return _invoke_scaffolds_call_async_only.__wrapped__(self, op, kwargs)


_invoke_scaffolds_call_async_only.__wrapped__ = Session._invoke
Session._invoke = _invoke_scaffolds_call_async_only


# T9-U (C3, 2026-11-23): save-time rules. An operation that owns a generate-time rule
# (foamflow/commands/save_rules.py) runs in one store transaction; a combination its
# save introduces and generation would refuse is refused with generation's own text,
# and nothing is saved. Appended so no cited line moves (FF-H712).
from . import save_rules as _save_rules  # noqa: E402
_save_rules.install(Session)
