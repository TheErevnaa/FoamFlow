# -*- coding: utf-8 -*-
import logging; from foamflow.openfoam.generation_report import writer_fault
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
        except (LookupError, TypeError, AttributeError, OSError, __import__('yaml').YAMLError):  # AUD-114: ValueError escapes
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
            for pair in __import__('foamflow.openfoam.constant.euler_pairs', fromlist=['x']).primary_first_elements(db.getElements(euler + '/pairs/pair'), RegionDB.getMaterial(self._rname)):  # LWB-093
                if not phase_matches(xml.getText(pair, 'dispersed')):
                    continue
                m = xml.getElement(pair, 'momentumTransportModel')
                turb = (m.text or '').strip() if m is not None else ''
                p = xml.getElement(pair, 'thermoTransportPrt')
                prt = (p.text or '').strip() if p is not None else ''
                break
        # MA-029: explicit model choices and Sct (FickianEddyDiffusivity.C:52).
        from foamflow.openfoam.constant.phase_transport_options import (
            phaseOption, phaseNumber, MULTICOMPONENT_ONLY_MODELS, LES_EXCLUDED_MODELS)
        from foamflow.openfoam.constant.momentum_transport_phase import PHASE_LES_MODELS
        _mid = RegionDB.getMaterial(self._rname) if phase_matches(RegionDB.getMaterial(self._rname)) else None
        if _mid is None and db.exists(euler + '/pairs'):
            for pair in __import__('foamflow.openfoam.constant.euler_pairs', fromlist=['x']).primary_first_elements(db.getElements(euler + '/pairs/pair'), RegionDB.getMaterial(self._rname)):
                if phase_matches(xml.getText(pair, 'dispersed')):
                    _mid = xml.getText(pair, 'dispersed')
                    break
        _lam_opt = phaseOption(self._rname, _mid, 'thermoTransportLaminarModel')
        _tur_opt = phaseOption(self._rname, _mid, 'thermoTransportTurbulentModel')
        _sct = phaseNumber(self._rname, _mid, 'thermoTransportSct')
        # AUD-021: the per-phase options are read BEFORE this early return, so Sct /
        # laminar / turbulent model are not silently dropped when neither the
        # momentum transport model nor Prt is set.
        if not turb and not prt and not _lam_opt and not _tur_opt and _sct is None:
            return None
        # AUD-020: phaseFluidThermophysicalTransportModels.C:43-68 registers only
        # Fourier, unityLewisFourier, eddyDiffusivity, unityLewisEddyDiffusivity; the
        # Fickian / MaxwellStefan / nonUnityLewis models exist only in
        # phaseFluidMulticomponentThermophysicalTransportModels.C.
        # build() swallows exceptions, so a refusal would silently drop the whole file:
        # fall back to the v13-valid default for that slot and warn instead.
        if (_lam_opt in MULTICOMPONENT_ONLY_MODELS
                or _tur_opt in MULTICOMPONENT_ONLY_MODELS) and not self._is_multicomponent(db, euler):
            if _lam_opt in MULTICOMPONENT_ONLY_MODELS:
                logger.warning("Phase '%s': laminar thermo transport '%s' needs a multicomponent phase "
                               "(not registered in v13 phaseFluidThermophysicalTransportModels.C); "
                               "using the default", self._phase_name, _lam_opt)
                _lam_opt = ''
            if _tur_opt in MULTICOMPONENT_ONLY_MODELS:
                logger.warning("Phase '%s': turbulent thermo transport '%s' needs a multicomponent phase "
                               "(not registered in v13 phaseFluidThermophysicalTransportModels.C); "
                               "using the default", self._phase_name, _tur_opt)
                _tur_opt = ''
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
        if _lam_opt:
            laminar_model = _lam_opt
        laminar = {'model': laminar_model}; _tur_opt = self._turbulent_model_ff0874(_tur_opt, db, euler)  # FF-0874
        ras = {'model': _tur_opt or 'eddyDiffusivity', 'Prt': prt_val}
        if _sct is not None:
            ras['Sct'] = _sct
        elif ras['model'] in ('FickianEddyDiffusivity', 'nonUnityLewisEddyDiffusivity'):
            # AUD-114: FickianEddyDiffusivity.C:52 / nonUnityLewisEddyDiffusivity.C:58
            # read Sct with no default; a blank would abort "keyword Sct is undefined".
            raise ValueError(
                "thermophysicalTransport.%s: the %s model needs Sct (v13 has no "
                "default); enter it on the Phase Transport tab of the phase-pair "
                "dialog." % (self._phase_name, ras['model']))
        if turb in PHASE_LES_MODELS and ras['model'] in LES_EXCLUDED_MODELS:
            # FA-A20-2: phaseFluidMulticomponentThermophysicalTransportModels.C:77-83
            raise ValueError(
                "thermophysicalTransport.%s: %s is not in the v13 LES table; under LES "
                "choose eddyDiffusivity, unityLewisEddyDiffusivity or "
                "nonUnityLewisEddyDiffusivity." % (self._phase_name, ras['model']))
        if turb in PHASE_LES_MODELS:
            # The phase runs LES; v13 selects the thermophysicalTransport block
            # by the phase simulationType, so the body goes under LES.
            return {'laminar': laminar, 'LES': ras} if not (db.exists(euler + '/thermoTransportSingleFrame') and (db.getValue(euler + '/thermoTransportSingleFrame') or '').strip().lower() == 'true') else {'LES': ras}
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
                except Exception as exc:
                    writer_fault('thermophysical_transport_phase._is_multicomponent', exc); logger.debug(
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


# T9-P2 (owner, 2026-11-24): the phase the Species & Combustion combustion model runs in is a reacting,
# multicomponent phase like one with a Per-Phase Sources entry. Wrapped so no cited line above moves.
_is_multicomponent_before_t9_p2 = ThermophysicalTransportPhase._is_multicomponent


def _is_multicomponent_t9_p2(self, db, euler) -> bool:
    if _is_multicomponent_before_t9_p2(self, db, euler):
        return True
    from foamflow.openfoam.constant.phase_combustion_properties import model_reacting_phase
    from foamflow.openfoam.constant.euler_phase_type import region_of_euler_xpath
    rname = getattr(self, '_rname', None)
    rname = region_of_euler_xpath(euler, db) if rname is None else rname
    return rname is not None and model_reacting_phase(rname, db) == self._phase_name


ThermophysicalTransportPhase._is_multicomponent = _is_multicomponent_t9_p2


# T9-P2b (owner, 2026-11-24): a chosen Phase type decides whether the phase's thermophysical transport is
# multicomponent (multicomponent*, reactingPhaseModel: rhoFluidMulticomponentThermo, phaseModels.C:163-247) or
# not (pure* types); without a choice the rule above stands. Stand-ins that carry only the eulerEuler xpath
# (phase_transport_options.phaseIsMulticomponent) resolve their region from it.
_is_multicomponent_before_t9_p2b = ThermophysicalTransportPhase._is_multicomponent


def _is_multicomponent_t9_p2b(self, db, euler) -> bool:
    from foamflow.openfoam.constant import euler_phase_type as ept
    rname = getattr(self, '_rname', None)
    if rname is None:
        rname = ept.region_of_euler_xpath(euler, db)
    chosen = ept.chosen_phase_type(rname, self._phase_name, db) if rname is not None else ''
    if chosen:
        return chosen in ept.MULTICOMPONENT
    return _is_multicomponent_before_t9_p2b(self, db, euler)


ThermophysicalTransportPhase._is_multicomponent = _is_multicomponent_t9_p2b


# ---- FF-0874: a multicomponent phase defaults to unityLewisEddyDiffusivity -------------------------------------
# v13 registers eddyDiffusivity in the multicomponent table (phaseFluidMulticomponentThermophysicalTransportModels.C)
# but its DEff(Yi)/divj(Yi) stop the run ("supports single component systems only", eddyDiffusivity.C:105-136,
# :221-234), and MulticomponentPhaseModel.C calls divj(Yi) in every species equation. v13's own default is
# unityLewisEddyDiffusivity (RASThermophysicalTransportModel.C:116-134).
def _turbulent_model_ff0874(self, tur_opt, db, euler):
    if not self._is_multicomponent(db, euler):
        return tur_opt
    if tur_opt == 'eddyDiffusivity':
        raise ValueError(
            "thermophysicalTransport.%s: eddyDiffusivity supports single component systems only in OpenFOAM 13 "
            "(eddyDiffusivity.C:105-136, :221-234), and this phase carries species; choose "
            "unityLewisEddyDiffusivity (the v13 default), nonUnityLewisEddyDiffusivity or FickianEddyDiffusivity "
            "on the Phase Transport tab of the phase-pair dialog." % self._phase_name)
    return tur_opt or 'unityLewisEddyDiffusivity'


ThermophysicalTransportPhase._turbulent_model_ff0874 = _turbulent_model_ff0874


# ---- NEW-L9-1 (AB1.C2-FIX L11): the transport predicate is the type the phaseProperties writer writes -----------
# A mixture-material phase with no chosen Phase type is written as multicomponentPhaseModel (phase_properties_euler,
# automatic rule), yet the rule above called it pure, so the four multicomponent-only models were not offered and
# laminar Fourier was written, which v13 stops on for a multicomponent thermo (Fourier.C:64-95, "supports single
# component systems only"). One predicate now: phase_properties_euler.writtenPhaseIsMulticomponent. A multicomponent
# phase then gets v13's own defaults, unityLewisFourier (laminarThermophysicalTransportModel.C:105-118) and
# unityLewisEddyDiffusivity (RASThermophysicalTransportModel.C:116-134), both in the multicomponent phase table
# (phaseFluidMulticomponentThermophysicalTransportModels.C:46,63,80). Rebound here so no cited line above moves.
def _is_multicomponent_l11(self, db, euler) -> bool:
    from foamflow.openfoam.constant import euler_phase_type as ept
    from foamflow.openfoam.constant.phase_properties_euler import writtenPhaseIsMulticomponent
    rname = getattr(self, '_rname', None)
    if rname is None:
        rname = ept.region_of_euler_xpath(euler, db)
    return writtenPhaseIsMulticomponent(db, rname, self._phase_name)


ThermophysicalTransportPhase._is_multicomponent = _is_multicomponent_l11


# ---- AB1.C2-FIX round 2 F2 / NEW-L9-3 (owner yes 2026-12-06): Fourier / eddyDiffusivity on a multicomponent phase ---
# A stored Fourier (laminar) or eddyDiffusivity (RAS/LES) on a phase that carries species stops OpenFOAM 13 in the
# species equation (phase_transport_options.SINGLE_COMPONENT_ONLY_MODELS). Generation refuses it with the reason
# and what is accepted (phase_transport_options.multicomponentRefusal, the text the saves use too); the stored value
# is never changed in silence. The raise is in a function named _structured_transport so the save rule
# U-O2-PHASE-THERMO-TRANSPORT (writer_save_rules.py, raisers by function name) judges it at models.multiphase.save.
# Appended so no cited line above moves (FF-H712).
_structured_transport_before_l9_3 = ThermophysicalTransportPhase._structured_transport


def _phase_mid(rname, phase_name):
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.stress_model_db import StressModelDB
    try:
        mids = StressModelDB.phaseMaterials(rname)       # fx12 (T9 C2, D10): the region's phases, primary first
    except Exception:                                    # noqa: BLE001 - no secondaries readable: the primary only
        mids = [RegionDB.getMaterial(rname)]
    for mid in mids:
        if mid is not None and (str(mid) == phase_name or MaterialDB.getOpenfoamName(mid) == phase_name):
            return mid
    return None


def _structured_transport(self):
    from foamflow.openfoam.constant.phase_transport_options import multicomponentRefusal, phaseOption
    db = CoreDB()
    euler = RegionDB.getXPath(self._rname) + '/phaseInteractions/interactionModels/eulerEuler'
    mid = _phase_mid(self._rname, self._phase_name)
    if mid is not None:
        stored = [phaseOption(self._rname, mid, key)
                  for key in ('thermoTransportLaminarModel', 'thermoTransportTurbulentModel')]
        why = [multicomponentRefusal(m, self._phase_name) for m in stored if multicomponentRefusal(m)]
        if why and self._is_multicomponent(db, euler):
            raise ValueError('thermophysicalTransport.%s: %s' % (self._phase_name, ' '.join(why)))
    return _structured_transport_before_l9_3(self)


_structured_transport.__wrapped__ = _structured_transport_before_l9_3
ThermophysicalTransportPhase._structured_transport = _structured_transport
