# -*- coding: utf-8 -*-
import yaml
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
import logging

logger = logging.getLogger(__name__)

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

    @staticmethod
    def _parcel_distribution(text):
        """parcelDistribution is a v13 `distribution` sub-dictionary
        (dripping.C:60-66). Authored as YAML mapping text; anything else is
        passed through unchanged."""
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError:
            return text
        return parsed if isinstance(parsed, dict) else text

    def _ejection(self, model, fct):
        """The `ejection` sub-dictionary for one film ejection model.

        dripping            deltaStable (required), minParticlesPerParcel
                            (default 1), parcelDistribution (required)
                            -- dripping/dripping.C:53-66
        curvatureSeparation deltaStable (0), deltaByR1Min (0) and patchRadii,
                            all in the Coeffs sub-dict: the constructor gets
                            that sub-dict (ejectionModelNew.C:55) and reads
                            patchRadii from it -- curvatureSeparation.C:166-180
        BrunDripping        ubarStar (1.62208), dCoeff (3.3), deltaStable (0),
                            minParticlesPerParcel (1) -- BrunDripping.C:53-68
        A blank optional field is not written, so the v13 default applies.
        """
        coeffs = {'deltaStable': fct.get('deltaStable', 0.0)}
        top = {}
        if model == 'BrunDripping':
            # DF-08 (2026-12-07): the field holds the value (v13 default 3.3,
            # BrunDripping.C:55-59) and is written as shown (the old "0 = omit"
            # rule is gone); only a blank is left out.
            if str(fct.get('dCoeff', '')).strip():
                coeffs['dCoeff'] = fct['dCoeff']
        if model in ('BrunDripping',) and str(fct.get('ubarStar', '')).strip():
            coeffs['ubarStar'] = fct['ubarStar']
        if model in ('BrunDripping', 'dripping') \
                and str(fct.get('minParticlesPerParcel', '')).strip():
            coeffs['minParticlesPerParcel'] = fct['minParticlesPerParcel']
        if model == 'dripping':
            # dripping.C:60-66 reads subDict("parcelDistribution") with no default (AUD-030).
            text = str(fct.get('parcelDistribution', '') or '').strip()
            dist = self._parcel_distribution(text) if text else None
            if not isinstance(dist, dict):
                raise ValueError(
                    'Film dripping ejection needs a parcelDistribution (a v13 distribution '
                    'dictionary, e.g. "type: uniform", "uniformDistribution: {minValue: 1e-3, '
                    'maxValue: 2e-3}"); OpenFOAM v13 has no default for it.')
            coeffs['parcelDistribution'] = dist
        if model == 'curvatureSeparation':
            if str(fct.get('deltaByR1Min', '')).strip():
                coeffs['deltaByR1Min'] = fct['deltaByR1Min']
            if str(fct.get('patchRadii', '')).strip():
                coeffs['patchRadii'] = fct['patchRadii'].strip()
        ejection = {'model': model, f'{model}Coeffs': coeffs}
        ejection.update(top)
        return ejection

    def build(self):
        if self._data is not None:
            return self

        self._data = {}
        inter = ModelsDB.getFilmInteractions()
        fct = inter.get('filmCloudTransfer', {})

        if fct.get('enabled') and fct.get('ejectionModel') != 'none':
            # SMC-027: v13 reads `ejection { model <name>; <name>Coeffs {...} }`
            # (ejectionModelNew.C:36,55). The old `type`/flat keys made the
            # solver fatal on "model"; `cloud`/`active` are read by nothing.
            self._data['filmCloudTransfer'] = {
                'type': 'filmCloudTransfer',
                'ejection': self._ejection(fct['ejectionModel'], fct),
            }
        elif fct.get('enabled'):
            # ejection is optional (filmCloudTransfer.C:65 tests dict.found).
            # FA-RE-010: ejection none is the bare transfer, as transferOnly.
            self._data['filmCloudTransfer'] = {'type': 'filmCloudTransfer'}

        fvt = inter.get('filmVoFTransfer', {})
        if fvt.get('enabled'):
            # SMC-029: filmVoFTransfer.C:66-74 reads deltaFactorToVoF,
            # alphaToVoF and transferRateCoeff; the model has no region/phase
            # keys (the VoF side is the VoFFilmTransfer fvModel).
            self._data['filmVoFTransfer'] = {
                'type': 'filmVoFTransfer',
                'deltaFactorToVoF': fvt.get('deltaFactorToVoF', 1.0),
                'alphaToVoF': fvt.get('alphaToVoF', 0.5),
                'transferRateCoeff': fvt.get('transferRateCoeff', 0.1)
            }

        # Merge expert raw overrides
        expert_raw = self._db.getValue('/models/filmModels/expert/rawOverrides') or ''
        if expert_raw.strip():
            try:
                raw_data = yaml.safe_load(expert_raw) or {}
                if isinstance(raw_data, dict):
                    self._data.update(raw_data)
                else:
                    raise ValueError('not a keyword: value mapping')
            except Exception as exc:
                # FA-A64-1: a dropped raw box is a Generate error, not a log line
                from foamflow.openfoam.generation_report import GenerationReport
                GenerationReport.current().error(
                    f'Film raw overrides do not parse and were not written: {exc}')

        return self

