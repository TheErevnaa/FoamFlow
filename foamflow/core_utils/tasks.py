#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Background asyncio tasks that are held, logged and cancellable (GH S8: STB-14, STB-23).

spawn() replaces a bare asyncio.ensure_future / create_task. The event loop keeps
only a weak reference to a task, so a fire-and-forget task can be collected while
it runs, and its exception is never retrieved. spawn() keeps a strong reference
until the task is done, reports a failure through diagnostics.report_exception
(log + non-modal notice), and groups tasks by `owner` so they can be cancelled
together: when a QObject owner is destroyed, or when the project closes
(owner=PROJECT, cancel_project()).

guardedAsyncSlot() is qasync.asyncSlot with the slot's errors caught: a failed
number parse shows a short warning on the slot's widget; anything else is
reported through diagnostics.

Qt and qasync are imported lazily so service code can use this module.
"""

import asyncio
import functools
import logging
import sys
from typing import Any, Awaitable, Hashable, Optional

from foamflow.core_utils import diagnostics

logger = logging.getLogger(__name__)

# Owner key for tasks that belong to the open project; cancel_project() cancels them.
PROJECT = 'foamflow.project'

_tasks: set = set()                 # strong references to every pending task
_byOwner: dict = {}                 # owner key -> set of tasks
_hookedOwners: set = set()          # QObject owner keys whose `destroyed` is connected


class InvalidNumberError(ValueError):
    """A numeric field holds text that is not a number. The message is user-readable."""


def parse_float(text: Any, field_name: str = '') -> float:
    """float(text) with a user-readable ValueError (InvalidNumberError) on bad input."""
    value = text.strip() if isinstance(text, str) else text
    try:
        return float(value)
    except (TypeError, ValueError):
        name = f' for {field_name}' if field_name else ''
        raise InvalidNumberError(f'Please enter a valid number{name}.') from None


def spawn(coro: Awaitable, *, owner: Any = None, name: Optional[str] = None,
          report: bool = True, loop: Optional[asyncio.AbstractEventLoop] = None) -> asyncio.Future:
    """Schedule `coro` like asyncio.ensure_future, hold it until done and report its failure.

    report=False: the task is still held and cancellable by owner, but a failure is
    not reported here; the caller that awaits the task owns the error.

    loop: the loop to schedule on (ensure_future's `loop`), for a caller that has
    already chosen one; None keeps ensure_future's own choice.

    Raises RuntimeError, as ensure_future does, when there is no event loop.
    """
    try:
        task = asyncio.ensure_future(coro, loop=loop)
    except RuntimeError:
        if asyncio.iscoroutine(coro):
            coro.close()        # no loop: do not leave a "never awaited" warning behind
        raise
    if name and hasattr(task, 'set_name'):
        task.set_name(name)

    _tasks.add(task)
    key = None
    if owner is not None:
        key = _ownerKey(owner)
        _byOwner.setdefault(key, set()).add(task)
        _hookDestroyed(owner, key)
    task.add_done_callback(functools.partial(_onDone, key=key, name=name, report=report))
    return task


def cancel_owner(owner: Any) -> int:
    """Cancel the pending tasks of `owner`. Returns how many were cancelled."""
    tasks = _byOwner.pop(_ownerKey(owner), set())
    return _cancel(tasks)


def cancel_project() -> int:
    """Cancel the tasks owned by the open project. Call when the project closes."""
    return cancel_owner(PROJECT)


def cancel_all() -> int:
    """Cancel every pending spawned task."""
    _byOwner.clear()
    return _cancel(set(_tasks))


def pending(owner: Any = None) -> set:
    """The spawned tasks not yet done, all or only `owner`'s (for tests and diagnostics)."""
    tasks = _tasks if owner is None else _byOwner.get(_ownerKey(owner), set())
    return {t for t in tasks if not t.done()}


def guardedAsyncSlot(*types, **kwargs):
    """qasync.asyncSlot(*types) whose coroutine cannot fail silently.

    A ValueError from a number parse shows "Please enter a valid number." on the
    slot's widget and the slot returns; any other exception goes to
    diagnostics.report_exception.
    """
    import qasync

    def decorator(fn):
        @functools.wraps(fn)
        async def guarded(*args, **kw):
            try:
                return await fn(*args, **kw)
            except asyncio.CancelledError:
                raise
            except ValueError as exc:
                if not _isNumberError(exc):
                    diagnostics.report_exception(exc, context=fn.__qualname__)
                    return None
                logger.info('%s: invalid number: %s', fn.__qualname__, exc)
                await _warnInvalidNumber(args[0] if args else None, exc)
            except Exception as exc:
                diagnostics.report_exception(exc, context=fn.__qualname__)
            return None

        return qasync.asyncSlot(*types, **kwargs)(guarded)

    return decorator


# ---------------------------------------------------------------- internals

def _ownerKey(owner: Any) -> Hashable:
    if _isQObject(owner):
        return ('qobject', id(owner))
    try:
        hash(owner)
    except TypeError:
        return ('object', id(owner))
    return owner


def _isQObject(obj: Any) -> bool:
    qtcore = sys.modules.get('PySide6.QtCore')
    return qtcore is not None and isinstance(obj, qtcore.QObject)


def _hookDestroyed(owner: Any, key: Hashable) -> None:
    if key in _hookedOwners or not _isQObject(owner):
        return
    try:
        owner.destroyed.connect(functools.partial(_onOwnerDestroyed, key))
    except (RuntimeError, AttributeError):
        logger.debug('tasks: cannot watch owner %r', key, exc_info=True)
        return
    _hookedOwners.add(key)


def _onOwnerDestroyed(key: Hashable, *_args) -> None:
    _hookedOwners.discard(key)
    _cancel(_byOwner.pop(key, set()))


def _cancel(tasks) -> int:
    count = 0
    for task in tasks:
        if not task.done():
            task.cancel()
            count += 1
    return count


def _onDone(task: asyncio.Future, *, key: Optional[Hashable], name: Optional[str],
            report: bool = True) -> None:
    _tasks.discard(task)
    if key is not None:
        group = _byOwner.get(key)
        if group is not None:
            group.discard(task)
            if not group:
                _byOwner.pop(key, None)
    if task.cancelled() or not report:
        return
    exc = task.exception()
    if exc is not None:
        context = name or (task.get_name() if hasattr(task, 'get_name') else '')
        diagnostics.report_exception(exc, context=context)


def _isNumberError(exc: ValueError) -> bool:
    if isinstance(exc, InvalidNumberError):
        return True
    text = str(exc)
    return (text.startswith('could not convert string to float')
            or text.startswith('invalid literal for int()'))


def _numberMessage(exc: ValueError) -> str:
    if isinstance(exc, InvalidNumberError):
        return str(exc)
    return 'Please enter a valid number.'


async def _warnInvalidNumber(target: Any, exc: ValueError) -> None:
    from PySide6.QtWidgets import QWidget
    from widgets.async_message_box import AsyncMessageBox

    parent = target if isinstance(target, QWidget) else None
    try:
        await AsyncMessageBox().warning(parent, 'Input error', _numberMessage(exc))
    except Exception as boxError:      # the warning itself must not hide the slot's error
        diagnostics.report_exception(boxError, context='guardedAsyncSlot warning')
