# -*- coding: utf-8 -*-
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

class FilmMomentumTransport(DictionaryFile):
    """constant/<region>/momentumTransport for film region."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'momentumTransport'
        )
        self._rname = rname

    def build(self):
        if self._data is not None:
            return self

        mt = ModelsDB.getFilmMomentumTransport()
        sim_type = mt.get('simulationType', 'laminar')
        model = mt.get('model', 'none')
        if model == 'none':
            model = 'laminar' if sim_type == 'laminar' else 'none'

        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            if model == 'laminar':
                model = 'Stokes'

        # AUDIT (generated-default, intentional): only simulationType + the model
        # name are authored; if a RAS film simulationType is selected its model
        # coefficients fall back to OpenFOAM defaults (film RAS tuning is niche and
        # not currently exposed). To make them user-editable, apply the DPM
        # Part-A shape (registry coeffBlock + typed coeffs + dialog). Non-blocking.
        self._data = {
            'simulationType': sim_type,
            sim_type: {
                'model': model
            }
        }

        return self
