# -*- coding: utf-8 -*-
import yaml
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

class FvModelsFilm(DictionaryFile):
    """fvModels for film region — cloud transfer + ejection + expert overrides."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'fvModels'
        )
        self._rname = rname
        self._db = CoreDB()

    def build(self):
        if self._data is not None:
            return self

        self._data = {}
        inter = ModelsDB.getFilmInteractions()
        fct = inter.get('filmCloudTransfer', {})

        if fct.get('enabled') and fct.get('ejectionModel') != 'none':
            self._data['filmCloudTransfer'] = {
                'type': 'filmCloudTransfer',
                'cloud': fct.get('targetCloudRegion', 'cloud'),
                'active': True,
                'ejection': {
                    'type': fct['ejectionModel'],
                    'deltaStable': fct.get('deltaStable', 0.0),
                    'dCoeff': fct.get('dCoeff', 0.0)
                }
            }

        fvt = inter.get('filmVoFTransfer', {})
        if fvt.get('enabled'):
            self._data['filmVoFTransfer'] = {
                'type': 'filmVoFTransfer',
                'active': True,
                'region': fvt.get('targetVoFRegion', 'fluid'),
                'phase': fvt.get('targetPhase', 'liquid'),
                'deltaFactor': fvt.get('deltaFactorToVoF', 0.0),
                'alphaToVoF': fvt.get('alphaToVoF', 0.0),
                'transferRateCoeff': fvt.get('transferRateCoeff', 0.0)
            }

        # Merge expert raw overrides
        expert_raw = self._db.getValue('/models/filmModels/expert/rawOverrides') or ''
        if expert_raw.strip():
            try:
                raw_data = yaml.safe_load(expert_raw) or {}
                if isinstance(raw_data, dict):
                    self._data.update(raw_data)
            except Exception:
                pass

        return self

