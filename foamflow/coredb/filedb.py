#!/usr/bin/env python
# -*- coding: utf-8 -*-

import shutil
import logging
import os
from enum import Enum
from pathlib import Path

logger = logging.getLogger(__name__)

import pandas as pd
import h5py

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

    def __init__(self, projectPath):
        self._filePath = projectPath / self.FILE_NAME
        self._tmpPath = projectPath / 'configuration'
        self._modifiedAfterSaved = False
        self._backupFiles = []
        self._backupModified = []

        if self._filePath.is_file():
            shutil.copy(self._filePath, self._tmpPath)

        if coredb.loaded():
            coredb.CoreDB().registerTransactionListener(self)

    @property
    def isModified(self):
        return self._modifiedAfterSaved

    def on_transaction_enter(self):
        self._backupModified.append(self._modifiedAfterSaved)
        if self._tmpPath.is_file():
            backup_path = self._tmpPath.with_name(f"{self._tmpPath.name}.bak{len(self._backupFiles)}")
            try:
                shutil.copy(self._tmpPath, backup_path)
                self._backupFiles.append(backup_path)
            except Exception as e:
                logger.exception(f"Failed to back up tmpPath HDF5 file: {e}")
                self._backupFiles.append(None)
        else:
            self._backupFiles.append(None)

    def on_transaction_exit(self, is_rollback):
        if not self._backupFiles:
            return
        backup_path = self._backupFiles.pop()
        prev_modified = self._backupModified.pop()

        if is_rollback:
            self._modifiedAfterSaved = prev_modified
            if backup_path is not None:
                try:
                    if self._tmpPath.is_file():
                        self._tmpPath.unlink()
                    shutil.copy(backup_path, self._tmpPath)
                except Exception as e:
                    logger.exception(f"Failed to restore HDF5 file backup: {e}")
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
            store.put(name, df)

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
        self._save(self._filePath)

    def saveAs(self, directory):
        self._save(directory / 'configuration.h5')
        self._modifiedAfterSaved = False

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
            store.put(key, df)
            store.get_storer(key).attrs.fileName = filePath.name

        self._modifiedAfterSaved = True

        return key

    def _save(self, filePath):
        filePath = Path(filePath)
        tempPath = filePath.with_suffix('.h5.tmp')
        
        if self._tmpPath.is_file():
            shutil.copy(self._tmpPath, tempPath)
            
        coredb.CoreDB().save(tempPath)
        
        if tempPath.is_file():
            fd = None
            try:
                fd = os.open(tempPath, os.O_RDWR)
                os.fsync(fd)
            except Exception as e:
                logger.debug(f"Failed to fsync temp file: {e}")
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except Exception as e:
                        logger.debug(f"Failed to close file descriptor: {e}")
                        
            try:
                if filePath.is_file():
                    filePath.unlink()
                tempPath.rename(filePath)
            except Exception as e:
                logger.exception(f"Failed to atomically replace project file: {e}")
                raise
                
        self._modifiedAfterSaved = False
