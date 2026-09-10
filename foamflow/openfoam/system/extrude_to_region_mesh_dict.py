# -*- coding: utf-8 -*-
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.models_db import ModelsDB

class ExtrudeToRegionMeshDict(DictionaryFile):
    """extrudeToRegionMeshDict dictionary writer."""

    def __init__(self, rname: str = ''):
        super().__init__(
            FileSystem.caseRoot(),
            self.systemLocation(rname),
            'extrudeToRegionMeshDict'
        )
        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        params = ModelsDB.getFilmParams()
        source_patches = [p.strip() for p in params.get('sourcePatches', '').split(',') if p.strip()]
        if not source_patches:
            source_patches = [p.strip() for p in params.get('sourcePatches', '').split() if p.strip()]

        self._data = {
            'region': params.get('filmRegionName', 'film'),
            'extrudeModel': params.get('extrudeModel', 'linearNormal'),
            'oneDPolyPatchType': 'filmWall',
            'extrudeModelCoeffs': {
                'nLayers': int(params.get('nLayers', 1)),
                'thickness': float(params.get('thickness', 1e-4)),
            },
            'sourcePatches': source_patches
        }
        return self
