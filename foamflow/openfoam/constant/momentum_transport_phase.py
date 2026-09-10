# -*- coding: utf-8 -*-
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.constant.granular_phase import (
    GranularPhaseConfig, defaultPhasePressureCoeffs)


class MomentumTransportPhase(TurbulenceProperties):
    """Writer for constant/momentumTransport.<phase> in multiphase cases.

    For an ordinary fluid phase this defers to the global turbulence selection
    (inherited from :class:`MomentumTransport`).  When the phase is a dispersed
    solid phase configured with kinetic-theory granular models, it instead emits
    the ``RAS { model kineticTheory; ... }`` block expected by multiphaseEuler.
    """

    def __init__(self, rname: str, phase_name: str, mid: str | None = None):
        super().__init__(rname)
        # Override the object name to momentumTransport.<phase>
        self._header['object'] = f'momentumTransport.{phase_name}'
        self._phase_name = phase_name
        self._phase_mid = mid

    def build(self):
        if self._data is not None:
            return self

        raw = self._phase_raw_override()
        if raw is not None:
            self._data = raw
            return self

        structured = self._phase_structured_turbulence()
        if structured is not None:
            self._data = structured
            return self

        granular = GranularPhaseConfig.forDispersedPhase(self._rname, self._phase_mid)
        if granular is not None:
            self._data = granular.momentumTransportData()
            return self

        return super().build()

    @staticmethod
    def _number(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    def _phase_structured_turbulence(self):
        """Structured per-phase turbulence selection (T3.6): a phase may carry its
        own momentumTransport model (e.g. gas laminar while the continuous liquid is
        RAS kOmegaSSTSato). The continuous phase reads ``primaryMomentumTransportModel``;
        a dispersed phase reads its pair's ``momentumTransportModel``. Emits the
        standard RAS/laminar block; absent -> defer to the region-wide selection."""
        try:
            from foamflow.coredb.coredb import CoreDB
            from foamflow.coredb.region_db import RegionDB
            import foamflow.coredb.libdb as xml
            if self._phase_mid is None:
                return None
            db = CoreDB()
            euler = (RegionDB.getXPath(self._rname)
                     + '/phaseInteractions/interactionModels/eulerEuler')
            model = None
            coeffs_raw = ''
            if str(self._phase_mid) == str(RegionDB.getMaterial(self._rname)):
                # Continuous (primary) phase — no interaction pair.
                if db.exists(euler + '/primaryMomentumTransportModel'):
                    model = (db.getValue(euler + '/primaryMomentumTransportModel') or '').strip()
                if db.exists(euler + '/primaryMomentumTransportCoeffs'):
                    coeffs_raw = db.getValue(euler + '/primaryMomentumTransportCoeffs') or ''
            else:
                base = euler + '/pairs'
                if not db.exists(base):
                    return None
                for pair in db.getElements(base + '/pair'):
                    if xml.getText(pair, 'dispersed') != str(self._phase_mid):
                        continue
                    el = xml.getElement(pair, 'momentumTransportModel')
                    model = (el.text or '').strip() if el is not None else ''
                    ce = xml.getElement(pair, 'momentumTransportCoeffs')
                    coeffs_raw = (ce.text or '') if ce is not None else ''
                    break
            if not model:
                return None
            if model == 'laminar':
                return {'simulationType': 'laminar'}
            ras = {'model': model, 'turbulence': 'on'}
            # A model with structured coefficients (kinetic-theory phasePressure:
            # preAlphaExp / expMax / g0 — pipeBend particles) carries a
            # <model>Coeffs sub-dict, authored as a YAML body on the pair option.
            if coeffs_raw.strip():
                import yaml
                coeffs = yaml.safe_load(coeffs_raw)
                if isinstance(coeffs, dict) and coeffs:
                    ras[f'{model}Coeffs'] = {k: self._number(v) for k, v in coeffs.items()}
            if model == 'phasePressure':
                ras['phasePressureCoeffs'] = self._phasePressureDefaults(
                    ras.get('phasePressureCoeffs'))
            return {'simulationType': 'RAS', 'RAS': ras}
        except Exception:
            return None
        return None

    def _phasePressureDefaults(self, authored: dict | None) -> dict:
        """FF-0069: fill in the coefficients `phasePressure` cannot start without.

        The Turbulence column is a plain combo with no coefficient fields, so
        selecting `phasePressure` there authors nothing and v13 stops at
        `phasePressureModel`'s constructor, which looks up preAlphaExp / expMax
        / g0 with no default.  The other six models in that column carry C++
        defaults, so this is one model's requirement, not a general rule about
        omitted sub-dicts.

        The values are the granular ones the product already writes on the
        kinetic-theory path: when the pair has a granular block they come from
        it (so anything typed in the Euler pair dialog is honoured), otherwise
        from `granular.phasePressureCoeffs` in the v13 multiphase options.
        Anything authored on the pair's own YAML coefficient body wins over
        both -- the defaults only fill the keys it left out.
        """
        granular = GranularPhaseConfig.forDispersedPhase(self._rname, self._phase_mid)
        coeffs = (granular.phasePressureCoeffs() if granular is not None
                  else defaultPhasePressureCoeffs())
        if authored:
            coeffs.update(authored)
        return coeffs

    def _phase_raw_override(self):
        """Per-phase expert override: a YAML mapping that REPLACES the whole
        momentumTransport.<phase> content. Needed when phases carry asymmetric
        turbulence (Grossetete: gas laminar, liquid RAS kOmegaSSTSato) that the
        single region-wide turbulence selection cannot express.

        Stored as eulerEuler/rawPhaseMomentumTransport elements carrying a
        ``phase`` attribute naming the OpenFOAM phase.
        """
        try:
            from foamflow.coredb.coredb import CoreDB
            from foamflow.coredb.region_db import RegionDB
            import yaml
            db = CoreDB()
            base = (RegionDB.getXPath(self._rname)
                    + '/phaseInteractions/interactionModels/eulerEuler')
            if not db.exists(base + '/rawPhaseMomentumTransport'):
                return None
            for el in db.getElements(base + '/rawPhaseMomentumTransport'):
                if el.get('phase') == self._phase_name and (el.text or '').strip():
                    data = yaml.safe_load(el.text)
                    if isinstance(data, dict):
                        return data
        except Exception:
            return None
        return None

    def write(self):
        # The kinetic-theory / raw-override branches carry no raw-override
        # guard; only the inherited turbulence path validates raw momentum
        # overrides.
        if (self._phase_raw_override() is not None
                or self._phase_structured_turbulence() is not None
                or GranularPhaseConfig.forDispersedPhase(self._rname, self._phase_mid) is not None):
            self.build()
            self._write()
            return
        super().write()
