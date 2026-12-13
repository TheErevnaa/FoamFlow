# -*- coding: utf-8 -*-
"""All-or-none writes across several stores (FF-0291).

``command_transaction`` covers the project store (CoreDB) only. An operation
that also writes files -- a case file such as ``system/controlDict``, a JSON
store kept beside the project -- uses :func:`all_or_none`::

    with all_or_none('results.surfaces.function_object_set') as journal:
        journal.keep_file(control_dict)          # before the file is written
        journal.keep_json_store(editor_store)    # its in-memory data and its file
        ... the writes ...
        journal.check_json_store(editor_store)   # its file really holds the data

Inside the block:

* the project store runs in one CoreDB transaction: a failure rolls back every
  CoreDB write made in the block, nested transactions included; a nested
  transaction that rolled back silently (a refused value caught by a helper)
  is a failure too;
* every file named by ``keep_file`` gets its earlier bytes back (a file that
  did not exist is removed again);
* every JSON store named by ``keep_json_store`` gets its earlier data back in
  memory and on disk.

A failure leaves the stores as they were and raises ``ExecutionFailed`` (the
command error the caller names, with ``rolled_back=True`` and the first fault
as ``cause``). If putting something back fails too, ``restore_failed`` lists
it. With no project open the CoreDB part is skipped (nothing to roll back).
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
from pathlib import Path
from typing import Callable, Optional

from .errors import CommandError, ExecutionFailed

logger = logging.getLogger(__name__)


class StoreJournal:
    """What to put back if the block fails."""

    def __init__(self):
        self._files: dict = {}            # resolved path -> (Path, bytes | None)
        self._stores: list = []           # (store, deep copy of its data)

    # -- what to keep
    def keep_file(self, path) -> None:
        """Remember ``path`` as it is now (its bytes, or that it does not exist).
        The first call for a path wins: later calls do not overwrite the first copy."""
        if path is None:
            return
        path = Path(path)
        key = str(path.resolve()) if path.exists() else str(path.absolute())
        if key in self._files:
            return
        self._files[key] = (path, path.read_bytes() if path.is_file() else None)

    def keep_json_store(self, store) -> None:
        """Remember a JSON store (an object with ``_data`` and ``path``): its data in
        memory and its file."""
        if store is None or any(s is store for s, _ in self._stores):
            return
        self._stores.append((store, copy.deepcopy(getattr(store, '_data'))))
        self.keep_file(getattr(store, 'path', None))

    @staticmethod
    def check_json_store(store) -> None:
        """Raise ``OSError`` when the store's file does not hold its in-memory data
        (a store that logs a failed write and goes on)."""
        path = getattr(store, 'path', None)
        if path is None:
            return
        path = Path(path)
        want = json.loads(json.dumps(getattr(store, '_data')))
        try:
            have = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise OSError(f'the store {path} was not written: {exc}') from exc
        if have != want:
            raise OSError(f'the store {path} was not written (its file holds older data)')

    # -- putting back
    def restore(self) -> list:
        """Put every kept file and store back. Returns what could not be put back."""
        failed = []
        for store, data in self._stores:
            try:
                store._data = copy.deepcopy(data)
            except Exception:                               # noqa: BLE001 - reported
                logger.exception('store journal: could not put back %r', store)
                failed.append(repr(store))
        for path, data in self._files.values():
            try:
                if data is None:
                    if path.exists():
                        path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            except OSError:
                logger.exception('store journal: could not put back %s', path)
                failed.append(str(path))
        return failed

    @property
    def files(self) -> list:
        return [str(p) for p, _ in self._files.values()]


@contextlib.contextmanager
def all_or_none(operation: str, *, reason: str = 'not_written',
                error: Callable[..., CommandError] = ExecutionFailed):
    """Run the block all-or-none over the project store and the journalled files
    and JSON stores (see the module text). ``reason`` is the error's reason."""
    from foamflow.coredb import coredb
    from .transaction import _RollbackWatch

    journal = StoreJournal()
    db = coredb.CoreDB() if coredb.loaded() else None
    watch = _RollbackWatch()
    if db is not None and hasattr(db, 'registerTransactionListener'):
        db.registerTransactionListener(watch)
    try:
        try:
            if db is None:
                yield journal
            else:
                with db:
                    yield journal
                    if watch.nested_rollbacks or db._lastError is not None:
                        raise OSError('the project store refused a write inside the operation')
        except BaseException as exc:
            failed = journal.restore()
            if not isinstance(exc, Exception):
                raise
            details = {'rolled_back': True}
            if failed:
                details['restore_failed'] = failed
            if isinstance(exc, CommandError):        # the operation's own error, kept as it is
                exc.details.update(details)
                raise
            raise error(str(exc) if not failed else f'{exc}; could not put back {", ".join(failed)}',
                        cause=exc, reason=reason, operation=operation, **details) from exc
    finally:
        if db is not None and hasattr(db, 'unregisterTransactionListener'):
            db.unregisterTransactionListener(watch)


__all__ = ['StoreJournal', 'all_or_none']
