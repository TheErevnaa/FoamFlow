#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class FaceAgglomerateDict(DictionaryFile):
    """Generate Foundation-v13 ``system/viewFactorsDict``."""

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(self._normalise_region(rname)),
                         'viewFactorsDict')
        self._rname = rname
        self._db = CoreDB()

    def build(self):
        if self._data is not None:
            return self

        params = ModelsDB.getViewFactorParams()
        enabled_patches = params.get('enabledPatches', '').split()
        dict_mode = params.get('dictMode', 'auto')

        self._data = {
            'writeFacesAgglomeration': True,
            'writeViewFactorMatrix': True,
            'dumpRays': False,
            'debug': 0,
        }
        for patch in enabled_patches:
            self._data[patch] = {
                'nFacesInCoarsestLevel': 200 if dict_mode == 'manual' else 100,
                'featureAngle': 30,
            }

        return self

    @staticmethod
    def _normalise_region(rname: str) -> str:
        return "" if rname in ("", "region0") else rname
