#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.openfoam.file_system import FileSystem


class G(DictionaryFile):
    DIMENSIONS = '[0 1 -2 0 0 0 0]'

    def __init__(self, region: str = ''):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(region), 'g')

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()

        self._data = {
            'dimensions': self.DIMENSIONS,
            'value': db.getVector(GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity/direction')
        }

        return self
