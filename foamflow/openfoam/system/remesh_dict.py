#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""``system/remeshDict``: every RemeshSettings value, for the remesh driver.

Written only when moving-body remeshing is switched on; with formulation off
no file is produced, so existing cases are unchanged.
"""

from foamflow.openfoam.file_system import FileSystem
from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class RemeshDict(DictionaryFile):
    def __init__(self, rname: str, minBufferThickness=None):
        super().__init__(FileSystem.caseRoot(), self.systemLocation('' if rname in ('', 'region0') else rname),
                         'remeshDict')
        self._rname = rname
        self._minBufferThickness = minBufferThickness

    def build(self):
        if self._data is not None:
            return self

        remesh = DynamicMeshService().getDynamicMesh().remeshForRegion(self._rname)
        self._data = remesh.toDictionary(self._minBufferThickness)
        return self
