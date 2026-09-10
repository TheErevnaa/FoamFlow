# -*- coding: utf-8 -*-
import logging
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem


logger = logging.getLogger(__name__)


class ThermophysicalTransportPhase(DictionaryFile):
    """Writer for constant/thermophysicalTransport.<phase> (multiphaseEuler).

    Driven entirely by an eulerEuler/rawPhaseThermophysicalTransport element
    carrying a ``phase`` attribute with a YAML body (wallBoiling family:
    ``RAS: {model: eddyDiffusivity, Prt: 1}``). Emits nothing when no element
    is present for the phase, so existing cases are unaffected.
    """

    def __init__(self, rname: str, phase_name: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            f'thermophysicalTransport.{phase_name}'
        )
        self._rname = rname
        self._phase_name = phase_name

    def build(self):
        if self._data is not None:
            return self
        try:
            import yaml
            db = CoreDB()
            base = (RegionDB.getXPath(self._rname)
                    + '/phaseInteractions/interactionModels/eulerEuler')
            if db.exists(base + '/rawPhaseThermophysicalTransport'):
                for el in db.getElements(base + '/rawPhaseThermophysicalTransport'):
                    if el.get('phase') == self._phase_name and (el.text or '').strip():
                        data = yaml.safe_load(el.text)
                        if isinstance(data, dict):
                            self._data = data
                        break
            if self._data is None:
                self._data = self._structured_transport()
        except Exception:
            logger.debug(
                'thermophysicalTransport.%s override skipped',
                self._phase_name, exc_info=True)
        return self

    def _structured_transport(self):
        """Structured per-phase thermophysicalTransport (T3.8): DERIVED from the
        phase's momentumTransport turbulence. A laminar phase emits
        ``laminar { model Fourier; }``; a RAS phase emits
        ``RAS { model eddyDiffusivity; Prt <n>; }`` (Prt from the per-phase
        thermoTransportPrt, default 1). Covers the continuous phase
        (primaryMomentumTransportModel / primaryThermoTransportPrt) and each
        dispersed phase (pair momentumTransportModel / thermoTransportPrt).
        Returns None when no per-phase turbulence is set (wallBoiling family)."""
        import foamflow.coredb.libdb as xml
        from foamflow.coredb.material_db import MaterialDB
        db = CoreDB()
        euler = (RegionDB.getXPath(self._rname)
                 + '/phaseInteractions/interactionModels/eulerEuler')
        turb, prt = '', ''
        def phase_matches(mid) -> bool:
            return str(mid) == self._phase_name or MaterialDB.getOpenfoamName(mid) == self._phase_name

        if phase_matches(RegionDB.getMaterial(self._rname)):
            if db.exists(euler + '/primaryMomentumTransportModel'):
                turb = (db.getValue(euler + '/primaryMomentumTransportModel') or '').strip()
            if db.exists(euler + '/primaryThermoTransportPrt'):
                prt = (db.getValue(euler + '/primaryThermoTransportPrt') or '').strip()
        elif db.exists(euler + '/pairs'):
            for pair in db.getElements(euler + '/pairs/pair'):
                if not phase_matches(xml.getText(pair, 'dispersed')):
                    continue
                m = xml.getElement(pair, 'momentumTransportModel')
                turb = (m.text or '').strip() if m is not None else ''
                p = xml.getElement(pair, 'thermoTransportPrt')
                prt = (p.text or '').strip() if p is not None else ''
                break
        if not turb and not prt:
            return None
        # Foundation v13 emits BOTH the laminar (Fourier) and RAS (eddyDiffusivity)
        # blocks per phase; OpenFOAM selects one at run time from the phase's
        # momentumTransport simulationType (wallBoiling family).
        try:
            prt_val = float(prt) if prt else 1
        except ValueError:
            prt_val = prt or 1
        # Foundation v13 usually emits BOTH the laminar (Fourier) and RAS
        # (eddyDiffusivity) blocks per phase (wallBoiling family) and selects one at
        # run time. Some cases ship only the RAS block (boilingBed) — authored via
        # the eulerEuler/thermoTransportSingleFrame flag, which emits only the block
        # matching the phase's turbulence (laminar -> Fourier, RAS model -> RAS).
        # A multicomponent (reacting / species-carrying) phase uses a Lewis-number
        # closure: plain Fourier fatals ("Fourier supports single component systems
        # only, ... select unityLewisFourier") for a fluidMulticomponentThermo phase
        # (titaniaSynthesis vapour). Single-component phases keep Fourier.
        laminar_model = 'unityLewisFourier' if self._is_multicomponent(db, euler) else 'Fourier'
        laminar = {'model': laminar_model}
        ras = {'model': 'eddyDiffusivity', 'Prt': prt_val}
        single = (db.exists(euler + '/thermoTransportSingleFrame')
                  and (db.getValue(euler + '/thermoTransportSingleFrame') or '').strip().lower() == 'true')
        if single:
            return {'laminar': laminar} if turb == 'laminar' else {'RAS': ras}
        return {'laminar': laminar, 'RAS': ras}

    def _is_multicomponent(self, db, euler) -> bool:
        """A phase whose thermo carries multiple species (fluidMulticomponentThermo):
        a structured multicomponentMixture, or a reacting phase (phaseChemistry /
        phaseCombustion). Such a phase needs a Lewis-number laminar transport model."""
        import yaml
        if db.exists(euler + '/structuredPhasePhysicalProperties'):
            for el in db.getElements(euler + '/structuredPhasePhysicalProperties'):
                if el.get('phase') != self._phase_name or not (el.text or '').strip():
                    continue
                try:
                    data = yaml.safe_load(el.text)
                    if isinstance(data, dict) and \
                            (data.get('thermoType') or {}).get('mixture') == 'multicomponentMixture':
                        return True
                except Exception:
                    logger.debug(
                        'Ignoring malformed structured physical properties for phase %s',
                        self._phase_name, exc_info=True)
        for tag in ('phaseChemistry', 'phaseCombustion',
                    'rawPhaseChemistryProperties', 'rawPhaseCombustionProperties'):
            if not db.exists(euler + '/' + tag):
                continue
            for el in db.getElements(euler + '/' + tag):
                if el.get('phase') == self._phase_name:
                    return True
        return False
