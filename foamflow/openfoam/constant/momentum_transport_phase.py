# -*- coding: utf-8 -*-
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.constant.granular_phase import (
    GranularPhaseConfig, defaultPhasePressureCoeffs)


# GG-432: LES models multiphaseEuler registers per phase (v13
# multiphaseEuler/momentumTransportModels/momentumTransportModels.C) plus the
# generic ones a phase may name; the per-phase column writes an LES block.
# AUD-037: phaseCompressibleMomentumTransportModels.C:79-83 registers only
# Smagorinsky and kEqn generically, so WALE/dynamicKEqn are not offered.
PHASE_LES_MODELS = ('NicenoKEqn', 'continuousGasKEqn', 'SmagorinskyZhang',
                    'Smagorinsky', 'kEqn')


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
        # FF-0112: kinetic theory governs; see _noticeKineticTheoryGoverns.
        granular = GranularPhaseConfig.forDispersedPhase(self._rname, self._phase_mid)
        structured = self._phase_structured_turbulence()
        if granular is not None:
            if structured is not None:
                self._noticeKineticTheoryGoverns()
            self._data = granular.momentumTransportData()
            return self
        if structured is not None:
            self._data = structured
            return self._withStressModel()
        super().build()
        return self._withStressModel()

    def _withStressModel(self):
        """FA-RL1-17: a laminar phase writes its material's laminar stress
        model; multiphaseEuler registers Stokes, generalisedNewtonian,
        lambdaThixotropic, Maxwell, Giesekus and PTT per phase
        (phaseCompressibleMomentumTransportModels.C:43-58)."""
        if (self._phase_mid is not None and isinstance(self._data, dict)
                and self._data.get('simulationType') == 'laminar'):
            from foamflow.openfoam.constant.phase_momentum_transport import build_stress_model_data
            self._data = {**self._data, **build_stress_model_data(self._phase_mid)}
        return self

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
            # FF-0112 item 3: removed the unauthored YAML coefficient reads.
            if str(self._phase_mid) == str(RegionDB.getMaterial(self._rname)):
                # Continuous (primary) phase — no interaction pair.
                if db.exists(euler + '/primaryMomentumTransportModel'):
                    model = (db.getValue(euler + '/primaryMomentumTransportModel') or '').strip()
                # FF-0112: removed the read of the primary phase's coefficient
                # element; no dialog wrote it and the schema declares none.
            else:
                base = euler + '/pairs'
                if not db.exists(base):
                    return None
                for pair in __import__('foamflow.openfoam.constant.euler_pairs', fromlist=['x']).primary_first_elements(db.getElements(base + '/pair'), RegionDB.getMaterial(self._rname)):  # LWB-093
                    if xml.getText(pair, 'dispersed') != str(self._phase_mid):
                        continue
                    el = xml.getElement(pair, 'momentumTransportModel')
                    model = (el.text or '').strip() if el is not None else ''
                    # FF-0112: removed the read of the pair's coefficient
                    # element, for the same reason as the primary phase's.
                    break
            if not model:
                return None
            if model == 'laminar':
                return {'simulationType': 'laminar'}
            if model in PHASE_LES_MODELS:
                return self._phaseLESBlock(model)
            ras = {'model': model, 'turbulence': 'on'}
            # FF-0112 item 3: removed the branch that emitted a <model>Coeffs
            # sub-dict from a YAML body on the pair option. Nothing in the
            # product authored that body -- no view file wrote it and the
            # schema declares it nowhere -- so the branch was unreachable.
            # The one live author of phasePressure coefficients is the Euler
            # pair dialog's granular block, read by _phasePressureDefaults,
            # and when that block is enabled build() emits kineticTheory and
            # never reaches this method's result (FF-0112 item 1).
            if model == 'phasePressure':
                # FF-0069's fill-in, now the only source of this sub-dict.
                ras['phasePressureCoeffs'] = self._phasePressureDefaults()
            return {'simulationType': 'RAS', 'RAS': ras}
        except Exception as exc:
            writer_fault('momentum_transport_phase._phase_structured_turbulence', exc); return None
        return None

    def _phaseLESBlock(self, model: str) -> dict:
        """GG-432 (t179 bubbleColumnLES): a per-phase LES model.

        v13 bubbleColumnLES ships momentumTransport.air LES continuousGasKEqn
        and momentumTransport.water LES NicenoKEqn, each with its own delta.
        The delta is the region's LES length-scale selection (cubeRootVol when
        none is set) with the same coefficient block the region writer emits.
        """
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        try:
            delta = TurbulenceModelsDB.getDeltaModel() or 'cubeRootVol'
        except Exception:  # noqa: BLE001 - no LES block authored
            delta = 'cubeRootVol'
        saved = self._data
        self._data = {'LES': {'model': model, 'turbulence': 'on', 'delta': delta}}
        try:
            self._constructDeltaCoeffs(delta)
            les = self._data['LES']
        finally:
            self._data = saved
        # MA-027: Cmub (NicenoKEqn.C:68, SmagorinskyZhang.C:64) and alphaInversion
        # (NicenoKEqn.C:66, continuousGasKEqn.C:63); only keywords the model reads.
        from foamflow.openfoam.constant.phase_transport_options import phaseNumber
        extra = {}
        for _key, _kw, _models in (
                ('momentumTransportCmub', 'Cmub', ('NicenoKEqn', 'SmagorinskyZhang')),
                ('momentumTransportAlphaInversion', 'alphaInversion',
                 ('NicenoKEqn', 'continuousGasKEqn'))):
            if model in _models:
                _v = phaseNumber(self._rname, self._phase_mid, _key)
                if _v is not None:
                    extra[_kw] = _v
        if extra:
            les[model + 'Coeffs'] = extra
        return {'simulationType': 'LES', 'LES': les}

    def _phasePressureDefaults(self) -> dict:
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
        FF-0112 removed the `authored` argument: only an unwritten element fed
        it, so the precedence it expressed could not be reached.
        """
        granular = GranularPhaseConfig.forDispersedPhase(self._rname, self._phase_mid)
        coeffs = (granular.phasePressureCoeffs() if granular is not None
                  else defaultPhasePressureCoeffs())
        # FF-0112: removed the merge of the `authored` argument over these;
        # the pair's granular block first, the v13 option file second.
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
        except Exception as exc:
            writer_fault('momentum_transport_phase._phase_raw_override', exc, dropped=True); return None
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

    def _noticeKineticTheoryGoverns(self):
        """Say which of the competing settings is in force.

        A queue with a sink, not a dialog. Case generation runs headless
        in the campaign harness, where a modal box does not time out, it
        waits forever; and a writer that can block is worse than the
        silence this entry is about.
        """
        try:
            from foamflow.openfoam.boundary_conditions.boundary_condition import (
                raiseFieldNotice)
        except Exception:
            return
        text = ('momentumTransport.%s: this phase has kinetic-theory '
                'granular flow enabled in the Euler pair dialog, so it is '
                'written with model kineticTheory. The Turbulence column '
                'selection for this phase is kept but not applied -- clear '
                'the kinetic-theory checkbox to use it.' % self._phase_name)
        try:
            raiseFieldNotice(text)
        except Exception:
            # The notice is the whole of this entry's fix; a sink that
            # fails must not swallow it silently (test_no_silent_excepts).
            import logging
            logging.getLogger(__name__).warning(
                'kinetic-theory notice not delivered: %s', text,
                exc_info=True)


def phaseStressFieldNames(rname: str, mid, phase_name: str) -> 'list[str]':
    """FA-RL1-17: the 0/ field a laminar phase's stress model reads MUST_READ:
    sigma.<phase> for Maxwell / Giesekus / PTT (Maxwell.C:143-153),
    lambdaThixotropic:lambda.<phase> for lambdaThixotropic
    (lambdaThixotropic.C:78-90); [] otherwise."""
    from foamflow.coredb.stress_model_db import StressModelDB
    sigma = StressModelDB.needsStressField(mid)
    if not (sigma or StressModelDB.needsLambdaField(mid)):
        return []
    data = MomentumTransportPhase(rname, phase_name, mid).build()._data
    if not isinstance(data, dict) or data.get('simulationType') != 'laminar':
        return []
    if sigma:
        return [f'sigma.{phase_name}']
    from foamflow.openfoam.boundary_conditions.thixotropic_lambda import field_name
    return [field_name(phase_name)]


def phaseStressFieldObjects(rname: str, mid, phase_name: str, reg_prop, time,
                            processor_no=None) -> list:
    """FA-RL1-17: writers for phaseStressFieldNames."""
    names = phaseStressFieldNames(rname, mid, phase_name)
    if not names:
        return []
    if names[0].startswith('sigma.'):
        from foamflow.openfoam.boundary_conditions.sigma import Sigma
        return [Sigma(reg_prop, time, processor_no, mid)]
    from foamflow.openfoam.boundary_conditions.thixotropic_lambda import ThixotropicLambda
    return [ThixotropicLambda(reg_prop, time, processor_no, phase_name)]


def overriddenGranularPhases(rname: str) -> 'list[str]':
    """FF-0131: granular phases whose raw override discards the model
    `kineticTheory:gs0.<phase>` is registered by.

    The Johnson-Jackson wall conditions on a granular phase are written
    off the phase ROLE (`euler_bc_policy.phase_role`, which resolves the
    same GranularPhaseConfig this module does) and look that field up
    unguarded. Only a momentum-transport model of kineticTheory registers
    it, so a phase that is granular by role and written as anything else
    does not run: it stops at boundary-condition evaluation.

    After FF-0112 the phase Turbulence column can no longer produce that
    combination -- kinetic theory governs and the column is disabled.
    The raw per-phase override still can, because it replaces the whole
    file by design. It has no writer in this product and no schema
    declaration, but `interactionModels` is an `xs:any processContents=
    "skip"` subtree, so a hand-edited or imported project loads one
    without complaint -- the same reason `_unsupportedBoundaryTypeErrors`
    exists for a boundary type the picker no longer offers.

    Returns the OpenFOAM phase names, so the caller can name them.
    """
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB

    names = []
    try:
        secondaries = RegionDB.getSecondaryMaterials(rname)
    except Exception as exc:
        writer_fault('momentum_transport_phase.overriddenGranularPhases', exc); return names
    for mid in secondaries:
        if GranularPhaseConfig.forDispersedPhase(rname, mid) is None:
            continue
        try:
            name = MaterialDB.getOpenfoamName(mid)
        except Exception as exc:
            writer_fault('momentum_transport_phase.overriddenGranularPhases', exc); continue
        raw = MomentumTransportPhase(rname, name, mid)._phase_raw_override()
        if not isinstance(raw, dict):
            continue
        ras = raw.get('RAS') or {}
        if not isinstance(ras, dict):
            ras = {}
        if str(ras.get('model') or '').strip() != 'kineticTheory':
            names.append(name)
    return names
