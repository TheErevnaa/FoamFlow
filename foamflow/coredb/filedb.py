#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import io
import itertools
import shutil
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor, wait as waitForFutures
from enum import Enum
from pathlib import Path

logger = logging.getLogger(__name__)

import pandas as pd
import h5py
from lxml import etree

from foamflow.coredb import coredb


class BcFileRole(Enum):
    BC_VELOCITY_COMPONENT = 'VelocityComponent'
    BC_VELOCITY_MAGNITUDE = 'VelocityMagnitude'
    BC_TEMPERATURE = 'Temperature'
    BC_FAN_CURVE = 'FanCurve'


class FileFormatError(Exception):
    pass


class FileDB:
    class Key(Enum):
        BATCH_CASES = 'BatchCases'
        SNAPSHOT_CASES = 'SnapshotCases'

    FILE_NAME = 'configuration.h5'

    _columnCounts = {
        BcFileRole.BC_VELOCITY_COMPONENT: 6,
        BcFileRole.BC_VELOCITY_MAGNITUDE: 4,
        BcFileRole.BC_TEMPERATURE: 4,
        BcFileRole.BC_FAN_CURVE: 0
    }

    def __init__(self, projectPath, recover=False):
        self._filePath = projectPath / self.FILE_NAME
        self._tmpPath = projectPath / 'configuration'
        self._modifiedAfterSaved = False
        self._backupFiles = []
        self._backupModified = []
        # STB-04: the recovery copy is written by a worker thread; a save or a
        # clean close bumps the epoch so a copy still in flight is dropped
        # instead of landing after the discard.
        self._recoveryLock = threading.Lock()
        self._recoveryEpoch = 0
        # WB3: saves handed to the save worker. A save asked for while an older
        # one waits makes the older one skip (newest wins); save() waits for them.
        self._saveLock = threading.Lock()
        self._latestSaveSeq = {}
        self._saveFutures = set()

        if self._filePath.is_file():
            shutil.copy(self._filePath, self._tmpPath)

        # STB-03: with recover=True (opening an existing project), a missing or
        # unreadable configuration.h5 is restored from a lone .bak; the working
        # copy is then refreshed from it. recoveredFrom tells the UI.
        self._recoveredFrom = self.recoverMainFile(projectPath) if recover else None
        if self._recoveredFrom is not None:
            shutil.copyfile(self._filePath, self._tmpPath)   # refresh the working copy
        if coredb.loaded():
            coredb.CoreDB().registerTransactionListener(self)

    TMP_SUFFIX = '.tmp'
    BAK_SUFFIX = '.bak'
    CORRUPT_SUFFIX = '.corrupt'
    # STB-04: timed copy of unsaved changes, written next to configuration.h5.
    RECOVERY_SUFFIX = '.recovery'
    # STB-19: a save writes the temp file and keeps one backup, so it needs
    # about twice the current size, plus a margin for HDF5 growth.
    SAVE_SPACE_MARGIN = 64 * 1024 * 1024

    @property
    def recoveredFrom(self):
        return self._recoveredFrom

    @property
    def isModified(self):
        return self._modifiedAfterSaved

    @property
    def workingCopyPath(self) -> Path:
        return self._tmpPath

    @property
    def recoveryPath(self) -> Path:
        return self.recoveryPathFor(self._filePath.parent)

    @classmethod
    def recoveryPathFor(cls, projectPath) -> Path:
        return Path(projectPath) / (cls.FILE_NAME + cls.RECOVERY_SUFFIX)

    @property
    def recoveryEpoch(self) -> int:
        return self._recoveryEpoch

    def workingCopyStamp(self):
        """(mtime_ns, size) of the working copy, or None. Changes when file
        data (boundary profiles, batch cases) is written."""
        try:
            st = self._tmpPath.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def writeRecovery(self, xml: bytes, epoch: int) -> bool:
        """STB-04. Write configuration.h5.recovery: the working copy with the
        settings tree *xml* (taken on the GUI thread) in place of the saved
        one. Meant for a worker thread. configuration.h5 is never touched.

        Returns False, leaving no file behind, when the working copy changed
        during the copy or a save/discard happened since *epoch*; the caller
        tries again later. Raises InsufficientDiskSpaceError or OSError.
        """
        recoveryPath = self.recoveryPath
        stagePath = recoveryPath.with_name(recoveryPath.name + self.TMP_SUFFIX)
        before = self.workingCopyStamp()
        size = before[1] if before else 0
        ensure_free_space(recoveryPath.parent, 2 * size + len(xml) + self.SAVE_SPACE_MARGIN,
                          'write a recovery copy of the project')
        try:
            if before is not None:
                shutil.copyfile(self._tmpPath, stagePath)
                if self.workingCopyStamp() != before:
                    stagePath.unlink()
                    return False
            with h5py.File(stagePath, 'a' if before is not None else 'w') as f:
                if 'configuration' in f.keys():
                    del f['configuration']
                f['configuration'] = xml
            fsync_file(stagePath)
            with self._recoveryLock:
                if epoch != self._recoveryEpoch:
                    stagePath.unlink()
                    return False
                replace_with_retry(stagePath, recoveryPath)
            return True
        except BaseException:
            if stagePath.exists():
                try:
                    stagePath.unlink()
                except OSError:
                    logger.debug(f'Could not remove {stagePath}', exc_info=True)
            raise

    def discardRecovery(self):
        """STB-04. Remove the recovery copy (after a save or a clean close)
        and drop any copy still being written."""
        with self._recoveryLock:
            self._recoveryEpoch += 1
            try:
                self.recoveryPath.unlink(missing_ok=True)
            except OSError:
                logger.warning(f'Could not remove {self.recoveryPath}', exc_info=True)

    def on_transaction_enter(self):
        self._backupModified.append(self._modifiedAfterSaved)
        if self._tmpPath.is_file():
            backup_path = self._tmpPath.with_name(f"{self._tmpPath.name}.bak{len(self._backupFiles)}")
            try:
                shutil.copy(self._tmpPath, backup_path)
                self._backupFiles.append(backup_path)
            except Exception as e:
                # Not silent: without this copy a rollback of the transaction
                # cannot restore the file data (see on_transaction_exit).
                logger.exception(f"Failed to back up tmpPath HDF5 file; a rollback of this "
                                 f"transaction cannot restore file data: {e}")
                try:
                    backup_path.unlink(missing_ok=True)
                except OSError:
                    logger.debug(f'Could not remove {backup_path}', exc_info=True)
                # T3-02: NOT None. None means "no working file existed", and
                # the rollback deletes the file then; here the file existed
                # and must be kept.
                self._backupFiles.append(_BACKUP_FAILED)
        else:
            self._backupFiles.append(None)

    def on_transaction_exit(self, is_rollback):
        if not self._backupFiles:
            return
        backup_path = self._backupFiles.pop()
        prev_modified = self._backupModified.pop()

        if backup_path is _BACKUP_FAILED:
            if is_rollback:
                # T3-02. The working file is kept as it is: changes made to file
                # data in this transaction stay, but nothing is lost.
                logger.error(f'Transaction rolled back without a backup of {self._tmpPath.name}; '
                             f'the working file is kept unchanged')
            return

        if is_rollback:
            self._modifiedAfterSaved = prev_modified
            if backup_path is not None:
                # T3-02: copy next to the working file, then swap it in, so a
                # failed copy leaves the working file in place.
                stagePath = self._tmpPath.with_name(self._tmpPath.name + self.TMP_SUFFIX)
                try:
                    shutil.copy(backup_path, stagePath)
                    replace_with_retry(stagePath, self._tmpPath)
                except Exception as e:
                    logger.exception(f"Failed to restore HDF5 file backup; the working file "
                                     f"is kept unchanged: {e}")
                    try:
                        stagePath.unlink(missing_ok=True)
                    except OSError:
                        logger.debug(f'Could not remove {stagePath}', exc_info=True)
            else:
                if self._tmpPath.is_file():
                    try:
                        self._tmpPath.unlink()
                    except Exception as e:
                        logger.exception(f"Failed to unlink unbacked HDF5 file: {e}")

        # Clean up backup file
        if backup_path is not None and backup_path.is_file():
            try:
                backup_path.unlink()
            except Exception as e:
                logger.exception(f"Failed to clean up backup file: {e}")

    def putBcFile(self, bcid, role, filePath):
        return self._saveFile(self._bcKey(bcid, role), Path(filePath), self._columnCounts[role])

    def getFileContents(self, key):
        if key:
            with pd.HDFStore(self._tmpPath) as store:
                if f'/{key}' in store.keys():
                    return store.get(key)
                else:
                    return None

        return None

    def getUserFileName(self, key):
        if key:
            with pd.HDFStore(self._tmpPath) as store:
                if f'/{key}' in store.keys():
                    return store.get_storer(key).attrs.fileName
                else:
                    return None

        return None

    def putText(self, key, data):
        with h5py.File(self._tmpPath, 'a') as f:
            if key in f.keys():
                del f[key]
            f[key] = data

        self._modifiedAfterSaved = True

    def getText(self, key):
        try:
            with h5py.File(self._tmpPath, 'r') as f:
                ds = f[key]
                val = ds[()]
                if isinstance(val, bytes):
                    return val.decode('utf-8')
                return val
        except KeyError:
            return None

    def putDataFrame(self, name, df):
        with pd.HDFStore(self._tmpPath) as store:
            store.put(name, df, track_times=True)

        self._modifiedAfterSaved = True

    def getDataFrame(self, name):
        with pd.HDFStore(self._tmpPath) as store:
            if f'/{name}' in store.keys():
                return store.get(name)
            else:
                return None

    def loadCoreDB(self):
        if coredb.loaded():
            raise AssertionError('Coredb has not been freed for a fresh load.')

        if self._filePath.is_file():
            db = coredb.loadDB(self._filePath)
            db.registerTransactionListener(self)
            return db

        raise FileNotFoundError

    def saveCoreDB(self):
        if coredb.loaded():
            db = coredb.CoreDB()
            db.save(self._filePath)
            db.registerTransactionListener(self)
            shutil.copy(self._filePath, self._tmpPath)
        else:
            raise AssertionError('CoreDB has not been created')

    def save(self):
        """Write configuration.h5 now, on the calling thread. A background save
        still in flight is waited for first, so the two never share the .tmp
        file. Raises InsufficientDiskSpaceError, ProjectSaveError or OSError;
        configuration.h5 is then the previous version."""
        self._save(self._filePath)

    def saveAs(self, directory):
        self._save(directory / 'configuration.h5')
        self._modifiedAfterSaved = False

    async def saveInBackground(self) -> bool:
        """WB3. save() without holding the GUI thread for the disk write.

        The settings tree and the working copy are read here, on the calling
        (GUI) thread, into one in-memory HDF5 image, byte for byte the file
        save() writes. The save worker then writes it with the same steps as
        save(): .tmp, fsync, .bak, os.replace, so configuration.h5 is the
        previous or the new version at every instant. Saves run one at a time,
        in order; one that has not started when a newer one is asked for is
        skipped.

        Returns True when this image is on disk, False when a newer save took
        its place. Raises like save().
        """
        job = self._snapshot(self._filePath)
        with self._saveLock:
            self._latestSaveSeq[job.filePath] = job.seq
            future = _saveExecutor().submit(self._writeIfLatest, job)
            self._saveFutures.add(future)
        future.add_done_callback(self._forgetSaveFuture)
        # Shielded: a cancelled caller must not cancel a write not yet started.
        written = await asyncio.shield(asyncio.wrap_future(future))
        if written:
            self._markSaved(job)
        return written

    @property
    def hasBackgroundSave(self) -> bool:
        with self._saveLock:
            return bool(self._saveFutures)

    def waitForBackgroundSave(self, timeout=None) -> bool:
        """Block until the background saves asked for so far have ended
        (written, skipped or failed). False on timeout."""
        with self._saveLock:
            futures = list(self._saveFutures)
        if not futures:
            return True
        _, notDone = waitForFutures(futures, timeout=timeout)
        return not notDone

    def _forgetSaveFuture(self, future):
        with self._saveLock:
            self._saveFutures.discard(future)

    def _writeIfLatest(self, job) -> bool:
        """Save worker: write *job* unless a newer save of the same file was
        asked for after it."""
        with self._saveLock:
            if self._latestSaveSeq.get(job.filePath) != job.seq:
                return False
        self._writeImage(job)
        return True

    def delete(self, key):
        if key:
            path = f'/{key}'
            with pd.HDFStore(self._tmpPath) as store:
                if path in store.keys():
                    del store[path]

            self._modifiedAfterSaved = True

    @classmethod
    def exists(cls, path):
        dbPath = path / cls.FILE_NAME

        return dbPath.is_file()

    def _bcKey(self, bcid, role):
        return f'bc{bcid}{role.value}'

    def _uniqKey(self, newKey, keys):
        key = newKey
        i = 1

        while f'/{key}' in keys:
            key = f'{newKey}_{i}'
            i += 1

        return key

    def _saveFile(self, key, filePath, columnCount):
        df = pd.read_csv(filePath, header=None, index_col=None)
        if columnCount and len(df.columns) != columnCount:
            raise FileFormatError

        with pd.HDFStore(self._tmpPath) as store:
            key = self._uniqKey(key, store.keys())
            store.put(key, df, track_times=True)
            store.get_storer(key).attrs.fileName = filePath.name

        self._modifiedAfterSaved = True

        return key

    def _save(self, filePath):
        self.waitForBackgroundSave()
        job = self._snapshot(filePath)
        self._writeImage(job)
        self._markSaved(job)

    def _snapshot(self, filePath) -> '_SaveJob':
        """WB3. The file a save writes, built in memory on the calling thread:
        the working copy with the current settings tree as its configuration."""
        filePath = Path(filePath)

        # STB-19: refuse early with a plain message instead of failing halfway.
        currentSize = max(self._tmpPath.stat().st_size if self._tmpPath.is_file() else 0,
                          filePath.stat().st_size if filePath.is_file() else 0)
        ensure_free_space(filePath.parent, 2 * currentSize + self.SAVE_SPACE_MARGIN, 'save the project')

        db = coredb.CoreDB()
        xml = etree.tostring(db.getXmlTree().getroot(), xml_declaration=True, encoding='UTF-8')
        stamp = self.workingCopyStamp()
        if stamp is None and self._filePath.is_file():
            # T3-02: the working copy is gone; take it from the saved file
            # again, so neither this save nor a later one drops the datasets
            # (BatchCases, profiles) it does not rewrite.
            logger.warning(f'{self._tmpPath.name} is missing; recreated from {self._filePath.name}')
            shutil.copyfile(self._filePath, self._tmpPath)
            stamp = self.workingCopyStamp()
        if stamp is not None:
            buffer = io.BytesIO(self._tmpPath.read_bytes())
            with h5py.File(buffer, 'a') as f:
                if 'configuration' in f.keys():
                    del f['configuration']
                f['configuration'] = xml
            image = buffer.getvalue()
        else:
            # A new file: the in-memory driver lays it out as a new file on disk.
            with h5py.File(self.FILE_NAME, 'w', driver='core', backing_store=False) as f:
                f['configuration'] = xml
                f.flush()
                image = f.id.get_file_image()

        return _SaveJob(filePath, image, db, db.configCount, stamp)

    def _writeImage(self, job):
        """Put *job*'s image in place of its configuration.h5. Any thread."""
        filePath = job.filePath
        tempPath = filePath.with_name(filePath.name + self.TMP_SUFFIX)
        bakPath = filePath.with_name(filePath.name + self.BAK_SUFFIX)

        try:
            with open(tempPath, 'wb') as f:
                f.write(job.image)
        except BaseException:
            # A partial .tmp is not a usable copy; configuration.h5 is untouched.
            try:
                tempPath.unlink(missing_ok=True)
            except OSError:
                logger.debug(f"Could not remove {tempPath}", exc_info=True)
            raise
        fsync_file(tempPath)

        # STB-03. Order of the swap, chosen so that at every instant at
        # least one complete configuration exists on disk AND the main
        # name is never missing:
        #   1. configuration.h5.tmp is complete and flushed (above).
        #   2. The current configuration.h5 is linked (or copied) to
        #      .bak.tmp, then os.replace'd onto .bak. The main file is
        #      not touched; the old .bak is replaced in one step.
        #   3. os.replace(tmp, configuration.h5) swaps the new version in
        #      atomically. If it fails, configuration.h5 is the previous
        #      version, untouched, and the new data stays in the .tmp.
        if filePath.is_file():
            self._rotateBackup(filePath, bakPath)
        try:
            replace_with_retry(tempPath, filePath)
        except OSError as e:
            logger.exception(f"Failed to replace project file {filePath}: {e}")
            raise ProjectSaveError(
                f'Could not replace {filePath.name} in {filePath.parent} (another program may be '
                f'holding it). The previous file is unchanged; the new data is kept in '
                f'{tempPath.name}.') from e

    def _markSaved(self, job):
        """GUI thread, once *job* is on disk: what it holds is no longer
        unsaved. Changes made after its snapshot stay unsaved."""
        db = job.db
        if coredb.loaded() and coredb.CoreDB() is db:
            db._configCountAtSave = max(db._configCountAtSave, job.configCount)
        if self.workingCopyStamp() == job.workingCopyStamp:
            self._modifiedAfterSaved = False
        if not self._modifiedAfterSaved and not db.isModified:
            self.discardRecovery()   # STB-04: the saved file now holds the changes

    @staticmethod
    def _rotateBackup(filePath: Path, bakPath: Path):
        stagePath = bakPath.with_name(bakPath.name + FileDB.TMP_SUFFIX)
        try:
            if stagePath.exists():
                stagePath.unlink()
            try:
                os.link(filePath, stagePath)   # instant, no data copy (NTFS, ext4)
            except OSError:
                shutil.copy2(filePath, stagePath)
            replace_with_retry(stagePath, bakPath)
        except OSError as e:
            # The save itself is still atomic; only the extra backup is missing.
            logger.warning(f"Could not keep a backup of {filePath.name} as {bakPath.name}: {e}",
                           exc_info=True)
            try:
                if stagePath.exists():
                    stagePath.unlink()
            except OSError:
                logger.debug(f"Could not remove {stagePath}", exc_info=True)

    @classmethod
    def isReadable(cls, path) -> bool:
        """True if *path* is an HDF5 file holding a configuration dataset
        that is a string of well-formed XML (T3-22: as CoreDB.load reads it;
        the schema check is left to the open, after migration)."""
        path = Path(path)
        if not path.is_file():
            return False
        try:
            with h5py.File(path, 'r') as f:
                if 'configuration' not in f:
                    return False
                ds = f['configuration']
                if h5py.check_string_dtype(ds.dtype) is None:
                    return False
                etree.fromstring(ds[()], etree.XMLParser(resolve_entities=False, no_network=True))
                return True
        except Exception:
            logger.debug(f"{path} is not a readable configuration file", exc_info=True)
            return False

    @classmethod
    def newerRecoveryCopy(cls, projectPath):
        """STB-04. The readable configuration.h5.recovery when it is newer
        than a READABLE configuration.h5 (or that is missing/unreadable)."""
        projectPath = Path(projectPath)
        recoveryPath = cls.recoveryPathFor(projectPath)
        if not cls.isReadable(recoveryPath):
            return None
        candidate = RecoveryCandidate(recoveryPath, 'recovery')
        mainPath = projectPath / cls.FILE_NAME
        try:
            if cls.isReadable(mainPath) and candidate.mtime <= mainPath.stat().st_mtime:
                return None
        except OSError:
            pass   # no saved file: the recovery copy is all there is
        return candidate

    @classmethod
    def findRecoveryCandidates(cls, projectPath) -> list:
        """STB-03. When configuration.h5 in *projectPath* is missing or
        unreadable, return the readable .tmp / .bak files next to it, newest
        first. STB-04: a recovery copy of unsaved changes that is newer than
        configuration.h5 is returned too, also when that file is fine.
        Returns [] when there is nothing to offer."""
        projectPath = Path(projectPath)
        mainPath = projectPath / cls.FILE_NAME
        recovery = cls.newerRecoveryCopy(projectPath)
        if cls.isReadable(mainPath):
            return [recovery] if recovery is not None else []

        candidates = [recovery] if recovery is not None else []
        for kind, suffix in (('tmp', cls.TMP_SUFFIX), ('bak', cls.BAK_SUFFIX)):
            path = mainPath.with_name(mainPath.name + suffix)
            if cls.isReadable(path):
                candidates.append(RecoveryCandidate(path, kind))

        return sorted(candidates, key=lambda c: c.mtime, reverse=True)

    @classmethod
    def restoreFromCandidate(cls, projectPath, candidatePath) -> Path:
        """Make *candidatePath* the project's configuration.h5. An unreadable
        main file is kept as configuration.h5.corrupt; the candidate itself is
        copied, not moved, so it stays available. Returns the main path."""
        projectPath = Path(projectPath)
        mainPath = projectPath / cls.FILE_NAME
        if cls.isReadable(mainPath):
            # STB-04: restoring unsaved changes over a good saved file; that
            # file stays available as configuration.h5.bak.
            cls._rotateBackup(mainPath, mainPath.with_name(mainPath.name + cls.BAK_SUFFIX))
        elif mainPath.exists():
            corruptPath = mainPath.with_name(mainPath.name + cls.CORRUPT_SUFFIX)
            replace_with_retry(mainPath, corruptPath)
            logger.warning(f"Unreadable {mainPath} kept as {corruptPath.name}")

        stagePath = mainPath.with_name(mainPath.name + '.restore' + cls.TMP_SUFFIX)
        shutil.copy2(candidatePath, stagePath)
        fsync_file(stagePath)
        replace_with_retry(stagePath, mainPath)
        logger.warning(f"Project configuration restored from {Path(candidatePath).name}")
        if Path(candidatePath) == cls.recoveryPathFor(projectPath):
            # Restored: the copy must not be offered again on the next open.
            Path(candidatePath).unlink(missing_ok=True)

        return mainPath

    @classmethod
    def recoverMainFile(cls, projectPath):
        """STB-03. If configuration.h5 is missing or unreadable and the only
        usable file is configuration.h5.bak, restore it (an unreadable main
        file is kept as .corrupt) and return the .bak path; else None.

        A .tmp (an interrupted save, newer than .bak) is never used
        automatically: it may hold the newest data and the next save would
        overwrite it. That choice is left to the open dialog through
        findRecoveryCandidates / restoreFromCandidate.
        """
        candidates = cls.findRecoveryCandidates(projectPath)
        if not candidates:
            return None
        if any(c.kind != 'bak' for c in candidates):
            # An interrupted save or a recovery copy of unsaved changes: only
            # the user decides (STB-04: the main file may even be fine).
            logger.warning(f'{projectPath} has an interrupted save or a recovery copy of unsaved '
                           f'changes; not recovering automatically')
            return None
        bak = candidates[0]
        logger.warning(f'{cls.FILE_NAME} in {projectPath} is missing or unreadable; '
                       f'restoring the previous saved version from {bak.path.name}')
        cls.restoreFromCandidate(projectPath, bak.path)
        return bak.path


class _SaveJob:
    """WB3. One save: the complete file image and what it was taken from."""
    _seqs = itertools.count(1)

    __slots__ = ('filePath', 'image', 'db', 'configCount', 'workingCopyStamp', 'seq')

    def __init__(self, filePath: Path, image: bytes, db, configCount: int, workingCopyStamp):
        self.filePath = filePath
        self.image = image
        self.db = db
        self.configCount = configCount
        self.workingCopyStamp = workingCopyStamp
        self.seq = next(self._seqs)


_executor = None
_executorLock = threading.Lock()


def _saveExecutor() -> ThreadPoolExecutor:
    """WB3. One save worker for the process. Its thread is not a daemon: at
    exit Python finishes the saves already handed to it before it stops."""
    global _executor
    with _executorLock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='foamflow-project-save')
        return _executor


class ProjectSaveError(OSError):
    """The new configuration could not be swapped in. The previous
    configuration.h5 is unchanged on disk."""


class RecoveryCandidate:
    """A readable configuration file found next to a missing or unreadable
    configuration.h5. kind is 'tmp' (an interrupted save), 'bak' (the
    previous saved version) or 'recovery' (STB-04: a timed copy of unsaved
    changes, newer than configuration.h5)."""

    def __init__(self, path: Path, kind: str):
        self.path = path
        self.kind = kind
        self.mtime = path.stat().st_mtime

    def __repr__(self):
        return f'RecoveryCandidate({self.kind}, {self.path})'


# Imported at the end of the module so the lines above, which the register
# cites by line, do not move.
from foamflow.core_utils.atomic_io import ensure_free_space, fsync_file, replace_with_retry  # noqa: E402

# T3-02: the transaction-start backup of the working file could not be made.
_BACKUP_FAILED = object()
