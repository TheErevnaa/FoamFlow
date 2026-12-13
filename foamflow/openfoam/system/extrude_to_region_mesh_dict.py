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
        # FF-0050: commas AND whitespace separate. Splitting on commas first and
        # on whitespace only when that found nothing turned 'wallA wallB' into
        # the single patch name 'wallA wallB' (an OpenFOAM word has no spaces).
        source_patches = params.get('sourcePatches', '').replace(',', ' ').split()

        # v13 grammar (extrudeToRegionMesh.C:1060-1182, extrudeModelNew.C,
        # tutorials/multiRegion/film/rivuletPanel): the patches are read from
        # `patches` -- `sourcePatches` was silently ignored and nothing was
        # extruded; the model is an `extrudeModel { type ...; }` sub-dict (an
        # `extrudeModelCoeffs` block is never looked up, so `nLayers` was
        # undefined); `adaptMesh` has no default. The film side of each
        # extruded patch is `mappedFilmWall`, the type the film wall BC
        # (polymesh/boundary.py) and v13's isothermalFilm expect.
        # AUD-102: linearDirection / linearRadial / wedge require direction / R / axisPt
        # (linearDirection.C:48, linearRadial.C:46), which FoamFlow has no input for;
        # extrudeToRegionMesh would exit on the missing keyword. Fall back to
        # linearNormal for such an old project.
        model = params.get('extrudeModel', 'linearNormal')
        if model != 'linearNormal':
            import logging
            logging.getLogger(__name__).warning(
                "extrudeModel '%s' needs keywords FoamFlow cannot write; using linearNormal", model)
            model = 'linearNormal'
        self._data = {
            'region': params.get('filmRegionName', 'film'),
            'patches': source_patches,
            'extrudeModel': {
                'type': model,
                'nLayers': int(params.get('nLayers', 1)),
                'expansionRatio': 1,
                'thickness': float(params.get('thickness', 1e-4)),
            },
            'adaptMesh': 'yes',
            'regionPatchTypes': ['mappedFilmWall'] * len(source_patches),
        }
        # FILM-F5: the created patches' types and names (extrudeToRegionMesh.C:556-728);
        # only what the user set differently is added, so an old project writes as before.
        from foamflow.services import film_extrude as fe
        self._data.update(fe.createdPatchEntries(
            source_patches, self._data['region'], self._rname,
            params.get('extrudeDirection', fe.OUTWARD),
            fe.parsePatchMap(params.get('filmWallPatchNames', '')),
            fe.parsePatchMap(params.get('topPatchTypes', '')),
            fe.parsePatchMap(params.get('topPatchNames', ''))))
        return self
