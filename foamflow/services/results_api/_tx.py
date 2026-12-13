# -*- coding: utf-8 -*-
"""One transaction per API mutation, with compensation (API_CONTRACTS §2.4).

``transaction()`` is ``with coredb.CoreDB():`` plus

* a compensation stack: a live-store mutation (``ScaffoldsDB._scaffolds``,
  ``GraphicsDB._reports``, Graphic field copies, a ``CustomBCModel`` instance
  dict) registers its undo with ``tx.compensate(fn)`` BEFORE it happens.  On
  any failure CoreDB restores its tree first (coredb.py ``__exit__``), then the
  undos run in reverse order;
* ``tx.after_commit(fn)``: success signals of a composite op are deferred until
  the outermost transaction committed, so a rolled-back op never announces;
* a silent rollback (``CoreDB._lastError`` set by a refused value inside the
  transaction, with no exception) is turned into ``PersistenceError`` -- the
  API never reports success for a write the store threw away.

The original typed API error propagates unchanged; any other exception becomes
``PersistenceError`` chained to it.  A nested ``transaction()`` that fails
undoes its own compensations at once; one that succeeds hands them (and its
after-commit callbacks) to the outer transaction.

``write_json_atomic`` is the write-temp-then-``os.replace`` rule for JSON
sidecars.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Callable, Iterable, Optional

from .errors import PersistenceError, ResultsApiError

logger = logging.getLogger(__name__)

_state = threading.local()


class Transaction:
    """Handle yielded by :func:`transaction`."""

    def __init__(self, parent: Optional['Transaction'] = None):
        self.parent = parent
        self._undos: list = []
        self._after: list = []
        self.committed = False
        self.rolled_back = False

    def compensate(self, undo: Callable[[], None]) -> None:
        """Register the undo of a live-store mutation about to happen."""
        self._undos.append(undo)

    def after_commit(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` once the outermost transaction committed (signals)."""
        self._after.append(fn)

    # -- internal
    def _run_undos(self) -> list:
        failures = []
        while self._undos:
            undo = self._undos.pop()
            try:
                undo()
            except Exception as exc:          # every undo must run
                logger.exception('compensation failed')
                failures.append(repr(exc))
        self._after.clear()
        self.rolled_back = True
        return failures

    def _commit(self) -> None:
        """Success: an inner transaction hands its undos/callbacks to the outer
        one (they live or die with the outer outcome); the outermost runs the
        after-commit callbacks."""
        self.committed = True
        if self.parent is not None:
            self.parent._undos.extend(self._undos)
            self.parent._after.extend(self._after)
            self._undos, self._after = [], []
            return
        after, self._after = self._after, []
        self._undos.clear()
        for fn in after:
            fn()


def _current() -> Optional[Transaction]:
    stack = getattr(_state, 'stack', None)
    return stack[-1] if stack else None


@contextlib.contextmanager
def transaction(compensate: Iterable[Callable[[], None]] = ()):
    """``with transaction() as tx:`` -- see the module docstring."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    parent = _current()
    tx = Transaction(parent)
    for undo in compensate:
        tx.compensate(undo)
    stack = getattr(_state, 'stack', None)
    if stack is None:
        stack = _state.stack = []
    stack.append(tx)
    completed = False
    try:
        try:
            with db:
                yield tx
                if db._lastError is not None:
                    raise PersistenceError(
                        f'the store refused a value inside the transaction ({db._lastError}); '
                        'the transaction was rolled back', code='store_refused',
                        store_error=str(db._lastError))
                completed = True
        finally:
            stack.pop()
        if not completed:
            # CoreDB swallowed a coredb.Cancel and restored its tree.
            raise PersistenceError('the transaction was cancelled and rolled back', code='cancelled')
    except BaseException as exc:
        failures = tx._run_undos()
        if failures and isinstance(exc, ResultsApiError):
            exc.details.setdefault('compensation_failures', failures)
        if isinstance(exc, ResultsApiError) or not isinstance(exc, Exception):
            raise
        raise PersistenceError(f'write failed and was rolled back: {exc}',
                               cause=type(exc).__name__) from exc
    tx._commit()


def write_json_atomic(path, data, *, indent: int = 2) -> bytes:
    """Write ``data`` as JSON to ``path`` through a temp file + ``os.replace``.

    Returns the bytes written.  On failure the old file is untouched and
    ``PersistenceError`` is raised.
    """
    path = Path(path)
    payload = json.dumps(data, indent=indent, sort_keys=True).encode('utf-8')
    try:
        fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=str(path.parent))
    except OSError as exc:
        raise PersistenceError(f'could not write {path}: {exc}', code='json_write', path=str(path)) from exc
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise PersistenceError(f'could not write {path}: {exc}', code='json_write', path=str(path)) from exc
    return payload


__all__ = ['Transaction', 'transaction', 'write_json_atomic']
