#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Timed recovery copy of a changed project (STB-04).

Every few minutes (AppSettings.getAutosaveIntervalMinutes, 0 = off) a project
with unsaved changes gets a recovery copy, configuration.h5.recovery, next to
its configuration.h5. The saved file is never written. On the next open,
project_recovery.offerRestore offers the copy when it is newer than the saved
file. A save or a clean close removes it.

The settings tree is serialised on the GUI thread (in memory, small: it does
not grow with the mesh). The file work runs in a worker thread, so a large
project does not stall the window. Mesh files are never copied.
"""

import asyncio
import logging

from lxml import etree
from PySide6.QtCore import QObject, QTimer

from foamflow.core_utils import tasks
from foamflow.core_utils.atomic_io import InsufficientDiskSpaceError
from foamflow.coredb import coredb
from foamflow.coredb.app_settings import AppSettings

logger = logging.getLogger(__name__)


class AutosaveService(QObject):
    """One per main window. ``isBlocked()`` returns True while a save, case
    generation or close runs; ``notify(text)`` shows a non-modal warning."""

    def __init__(self, parent=None, isBlocked=None, notify=None):
        super().__init__(parent)
        self._isBlocked = isBlocked or (lambda: False)
        self._notify = notify
        self._project = None
        self._lastStamp = None
        self._task = None
        self._spaceWarned = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)

    @property
    def timer(self) -> QTimer:
        return self._timer

    @property
    def pendingWrite(self):
        """The write in flight, or None."""
        return self._task

    def start(self, project, minutes=None):
        """Follow *project*; the interval comes from the application settings."""
        self.stop()
        self._project = project
        self._lastStamp = None
        if minutes is None:
            minutes = AppSettings.getAutosaveIntervalMinutes()
        if minutes > 0:
            self._timer.start(int(minutes * 60 * 1000))

    def stop(self):
        self._timer.stop()
        self._project = None

    def discard(self, project=None):
        """Clean close: stop and remove the recovery copy of *project* (the
        followed one by default). A write still in flight is dropped."""
        project = project if project is not None else self._project
        self.stop()
        fileDB = _fileDB(project)
        if fileDB is not None:
            fileDB.discardRecovery()

    def _stamp(self, fileDB):
        return coredb.CoreDB().configCount, fileDB.workingCopyStamp()

    def tick(self):
        """Take a snapshot and start the write. Returns the write task, or
        None when nothing was due."""
        project = self._project
        if project is None or (self._task is not None and not self._task.done()):
            return None
        try:
            if self._isBlocked() or getattr(project, 'isSaving', False):
                return None
            if not coredb.loaded() or not project.isModified:
                return None
            if coredb.inTransaction():
                return None   # the tree may be half built and rolled back; the next tick copies it
            fileDB = project.fileDB()
            stamp = self._stamp(fileDB)
            if stamp == self._lastStamp:
                return None   # nothing changed since the last copy
            # GUI thread: the settings tree is read here, never in the worker.
            root = coredb.CoreDB().getXmlTree().getroot()
            snapshot = etree.tostring(root, xml_declaration=True, encoding='UTF-8')
            epoch = fileDB.recoveryEpoch
        except Exception:
            logger.warning('Autosave snapshot failed', exc_info=True)
            return None

        self._task = tasks.spawn(self._write(fileDB, snapshot, epoch, stamp), owner=self,
                                 name='autosave recovery copy')
        return self._task

    async def _write(self, fileDB, snapshot, epoch, stamp):
        try:
            written = await asyncio.to_thread(fileDB.writeRecovery, snapshot, epoch)
        except InsufficientDiskSpaceError as e:
            logger.warning('Autosave skipped: %s', e)
            if not self._spaceWarned:
                self._spaceWarned = True
                if self._notify is not None:
                    self._notify(self.tr('Autosave is paused: {0}').format(str(e)))
            return False
        except Exception as e:
            logger.warning('Autosave failed', exc_info=True)
            if not getattr(self, '_failWarned', False):   # FA-A56-14: told once per failure run
                self._failWarned = True
                if self._notify is not None:
                    self._notify(self.tr('Autosave failed, the recovery copy is not up to date: '
                                         '{0}').format(str(e) or type(e).__name__))
            return False
        if written:
            self._lastStamp = stamp
            self._spaceWarned = False
            self._failWarned = False
            logger.info('Recovery copy written: %s', fileDB.recoveryPath)
        return written


def _fileDB(project):
    if project is None:
        return None
    try:
        return project.fileDB()
    except Exception:
        logger.debug('No project file store to clean up', exc_info=True)
        return None
