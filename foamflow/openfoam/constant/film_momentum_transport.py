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
        if sim_type != 'laminar':
            # MA-001: isothermalFilm registers only the laminar (Stokes) film
            # momentum model (filmCompressibleMomentumTransportModels.C:40-58);
            # a RAS entry from an older project is rejected by v13, so it is
            # written as the one model v13 has.
            sim_type = 'laminar'
        model = 'laminar'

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
        # GAP-V05-40..44: a non-Stokes laminar film model and its <model>Coeffs
        from foamflow.openfoam.v13.film_laminar_models import apply as _apply_film_laminar
        _apply_film_laminar(self._data)

        return self
