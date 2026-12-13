#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AH MW P0-01: the live case is kept until a replacing mesh is in.

Mesh import used to clear the live case (mesh, fields, results, processor
folders) before the incoming mesh was converted, so a failed or cancelled
conversion left no case at all. The converters and the mesh loader all work
on the live case root, so the old case is moved aside instead: one rename of
the case folder into a hidden folder beside it, together with a copy of the
configuration tree and the batch statuses. A failed or cancelled import puts
all three back; a successful one deletes the set-aside copy.
"""

import copy
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

from foamflow_core import utils

from foamflow.coredb import coredb


logger = logging.getLogger(__name__)

# The hidden folder that holds the set-aside case while an import runs. It is
# in the project folder, beside the case, so nothing reads it as case data.
BACKUP_PREFIX = '.meshReplaceBackup-'


class CaseBackup:
    """The live case set aside while a new mesh replaces it."""

    def __init__(self, casePath: Path, holder, tree, configCount, batchStatuses):
        self._casePath = Path(casePath)
        self._holder = holder
        self._tree = tree
        self._configCount = configCount
        self._batchStatuses = batchStatuses

    @property
    def holder(self):
        """The folder that holds the old case, or None when there was none."""
        return self._holder

    @property
    def savedCase(self):
        return None if self._holder is None else self._holder / self._casePath.name

    @classmethod
    def take(cls, casePath, project=None) -> 'CaseBackup':
        """Move the live case aside. Raises (and changes nothing) when the
        case folder cannot be moved, for example a file in it is open in
        another program (PermissionError)."""
        casePath = Path(casePath)
        db = coredb.CoreDB()
        tree = copy.deepcopy(db._xmlTree)
        configCount = db._configCount
        statuses = None
        if project is not None:
            try:
                statuses = copy.deepcopy(project.loadBatchStatuses())
            except Exception:
                logger.debug('Batch statuses not read before the mesh import', exc_info=True)

        holder = None
        if casePath.exists():
            holder = Path(tempfile.mkdtemp(prefix=BACKUP_PREFIX, dir=casePath.parent))
            try:
                os.replace(casePath, holder / casePath.name)
            except BaseException:
                shutil.rmtree(holder, ignore_errors=True)
                raise
        return cls(casePath, holder, tree, configCount, statuses)

    def restore(self, project=None):
        """Put the old case back: its files, its configuration tree and its
        batch statuses. The files of the failed import are removed first.
        Raises when the files cannot be put back; the old case then stays
        whole in ``savedCase``."""
        self._restoreFiles()
        self._restoreState(project)

    async def restoreAsync(self, project=None):
        """``restore`` with the slow file removal off the GUI thread."""
        import asyncio
        await asyncio.to_thread(self._restoreFiles)
        self._restoreState(project)

    def _restoreFiles(self):
        if self._holder is not None:
            saved = self.savedCase
            if self._casePath.exists():
                _removeTree(self._casePath)
            os.replace(saved, self._casePath)
            shutil.rmtree(self._holder, ignore_errors=True)
            self._holder = None

    def _restoreState(self, project):
        db = coredb.CoreDB()
        db._xmlTree = self._tree
        db._configCount = self._configCount
        coredb._reload_coredb_reader()

        if project is not None and self._batchStatuses is not None:
            try:
                project.updateBatchStatuses(self._batchStatuses)
            except Exception:
                logger.warning('Batch statuses not restored after the mesh import', exc_info=True)

    async def discardAsync(self):
        """``discard`` off the GUI thread (a held file is retried with sleeps)."""
        import asyncio
        await asyncio.to_thread(self.discard)

    def discard(self):
        """The new mesh is in: delete the set-aside case."""
        if self._holder is None:
            return
        try:
            _removeTree(self._holder)
        except Exception:
            logger.warning('The replaced case could not be deleted: %s', self._holder, exc_info=True)
        self._holder = None


def _removeTree(path: Path, attempts: int = 5, delay: float = 0.2):
    """rmtree with a few retries: a converter that was just cancelled can hold
    a file for a moment on Windows."""
    for attempt in range(attempts):
        try:
            utils.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
