# -*- coding: utf-8 -*-
"""One store transaction per command, with rollback detection.

``with command_transaction() as tx:`` is ``with coredb.CoreDB():`` plus:

* ``NoCase`` when no project is open;
* a **silent rollback** becomes ``PersistenceFailed``. CoreDB rolls a
  transaction back without raising in two ways: a refused value sets the
  transaction's ``_lastError`` (``CoreDB.setValue`` sets it before raising
  ``ValueException``; a body that catches the exception and goes on still
  loses every write of the transaction), and ``coredb.Cancel`` raised in the
  body is swallowed by ``CoreDB.__exit__``. Both are caught here two ways:
  ``_lastError`` is read just before the block closes, and a transaction
  listener (``CoreDB.registerTransactionListener``) records the ``is_rollback``
  flag CoreDB passes to ``on_transaction_exit`` for this transaction;
* rollbacks of transactions **nested** inside the command (a helper opening
  its own ``with db:`` and catching its own refusal) are counted in
  ``tx.nested_rollbacks``; they do not fail the command, because a nested
  try-and-fall-back is a legitimate pattern, but the session reports them;
* a command error raised in the body propagates unchanged (CoreDB has already
  restored its tree); a store refusal becomes ``ValidationFailed`` with the
  store's own text; any other exception becomes ``PersistenceFailed`` with
  the exception kept in ``cause``.
"""
from __future__ import annotations

import contextlib
from typing import Optional

from .errors import CommandError, NoCase, PersistenceFailed, from_exception, is_store_refusal


class _RollbackWatch:
    """A CoreDB transaction listener that follows one transaction (depth 1)
    and the transactions nested in it."""

    def __init__(self):
        self.depth = 0
        self.rolled_back: Optional[bool] = None
        self.nested_rollbacks = 0

    def on_transaction_enter(self):
        self.depth += 1

    def on_transaction_exit(self, is_rollback):
        if self.depth == 1:
            self.rolled_back = bool(is_rollback)
        elif is_rollback:
            self.nested_rollbacks += 1
        self.depth -= 1


class CommandTransaction:
    """Handle yielded by :func:`command_transaction`."""

    def __init__(self, db):
        self.db = db
        self.committed = False
        self.nested_rollbacks = 0


def require_case():
    """The open project's store, or ``NoCase``."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        raise NoCase('no project is open')
    return coredb.CoreDB()


@contextlib.contextmanager
def command_transaction():
    db = require_case()
    watch = _RollbackWatch()
    tx = CommandTransaction(db)
    add = getattr(db, 'registerTransactionListener', None)
    if add is not None:
        add(watch)
    completed = False
    try:
        try:
            with db:
                yield tx
                if db._lastError is not None:
                    raise PersistenceFailed(
                        'the store refused a value inside the command; nothing was saved',
                        reason='store_refused', store_error=str(db._lastError))
                completed = True
        except CommandError:
            raise
        except Exception as exc:
            if is_store_refusal(exc):
                raise from_exception(exc) from exc
            raise PersistenceFailed(f'the write failed and was rolled back: {exc}', cause=exc,
                                    reason='exception', exception=type(exc).__name__) from exc
    finally:
        remove = getattr(db, 'unregisterTransactionListener', None)
        if remove is not None:
            remove(watch)
        tx.nested_rollbacks = watch.nested_rollbacks
    if not completed:
        raise PersistenceFailed('the write was cancelled and rolled back', reason='cancelled')
    if watch.rolled_back:
        raise PersistenceFailed('the store rolled the command back; nothing was saved',
                                reason='rolled_back')
    tx.committed = True


__all__ = ['command_transaction', 'CommandTransaction', 'require_case']
