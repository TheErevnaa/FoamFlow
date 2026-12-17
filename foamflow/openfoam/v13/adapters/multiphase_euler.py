# -*- coding: utf-8 -*-
from typing import List, Optional, Any; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

import logging

logger = logging.getLogger(__name__)

from foamflow.openfoam.constant.phase_properties_euler import PhasePropertiesEuler
from foamflow.openfoam.constant.phase_physical_properties import PhasePhysicalProperties
from foamflow.openfoam.constant.momentum_transfer import MomentumTransfer
from foamflow.openfoam.constant.heat_transfer import HeatTransfer
from foamflow.openfoam.constant.momentum_transport_phase import MomentumTransportPhase
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.boundary_conditions.alpha import Alpha

class MultiphaseEulerAdapter(SolverFamilyAdapter):
    """Adapter for multiphaseEuler cases."""

    @property
    def family_key(self) -> str:
        return "euler_euler"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        files = ["phaseProperties", "momentumTransfer", "heatTransfer"]
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        if reference_pressure_required():
            files.append("pRef")
        db = CoreDBReader()
        for region in spec.regions:
            primary = RegionDB.getMaterial(region)
            secondaries = RegionDB.getSecondaryMaterials(region)
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                files.append(f"physicalProperties.{name}")
                if not _stationaryPhase(region, mid):  # GG-307/343
                    files.append(f"momentumTransport.{name}")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["p", "p_rgh"]
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        all_mids = [primary] + secondaries
        for mid in all_mids:
            name = MaterialDB.getOpenfoamName(mid)
            # GG-307/342: a stationary phase has no U, alphat or turbulence
            # fields (v13 bed / boilingBed 0/ ship only T.solid, alpha.solid).
            moving = not _stationaryPhase(region, mid)
            if moving:
                fields.append(f"U.{name}")
            # FF-H1350: every phase thermo reads T.<phase> MUST_READ, energy on or off (basicThermo.C:253-262)
            fields.append(f"T.{name}")
            if spec.energy_on and moving:
                fields.append(f"alphat.{name}")
            
            fields.append(f"alpha.{name}")

            # R2-fix C (LWB-026): each phase's own model picks its field set
            for tf in (_phaseTurbulenceFieldNames(spec, region, mid, name) if moving else ()):
                if tf != 'alphat':
                    fields.append(f"{tf}.{name}")
            if moving:  # FA-RL1-17
                from foamflow.openfoam.constant.momentum_transport_phase import phaseStressFieldNames
                fields.extend(phaseStressFieldNames(region, mid, name))

            # Kinetic theory: Theta.<phase> — ONLY for the granular dispersed
            # phase(s). Emitting Theta for every phase over-authors (tutorials
            # ship Theta.particles, never Theta.air).
            if spec.euler_kinetic_theory_enabled:
                from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
                if GranularPhaseConfig.kineticTheoryFor(region, mid) is not None:  # FA-A19-3
                    fields.append(f"Theta.{name}")

        # Euler mixture turbulence fields (not phase-qualified)
        if _mixtureSpec(spec, region) is not None:  # WB-008
            fields.extend(['km', 'epsilonm'])

        # Phase species pattern: <species>.<phase> — any phase (primary or
        # secondary) that is a mixture material carries per-specie fields
        # (bubbleColumnEvaporatingDissolving: multicomponent liquid primary).
        if spec.euler_phase_species_enabled:
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                species = MaterialDB.getSpecies(mid) or {n: n for n in _authoredPhaseSpecies(region, name)[0]}  # FF-1117c
                for sid, sname in species.items():
                    fields.append(f"{sname}.{name}")
            # Ydefault for Euler species cases (+ phase-qualified for
            # reacting phases)
            fields.append("Ydefault")
            for mid in [primary] + secondaries:
                if MaterialDB.getSpecies(mid) or _authoredPhaseSpecies(region, MaterialDB.getOpenfoamName(mid))[0]:  # FF-1117c
                    fields.append(f"Ydefault.{MaterialDB.getOpenfoamName(mid)}")

        # PBE fields
        from foamflow.coredb.coredb import CoreDB
        db = CoreDB()
        pbe_xpath = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler/populationBalance'
        pbe_enabled = spec.euler_pbe_enabled
        if pbe_enabled:
            n_groups = int(float(db.getValue(pbe_xpath + '/nGroups') if db.exists(pbe_xpath + '/nGroups') else '5'))
            for mid in secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(f"fDefault.{name}")
                # f.<phase> dropped (R2-fix C LWB-136): v13 never reads it
                for g in _pbeGroupsWritten(region, name, n_groups):
                    fields.append(f"f{g}.{name}")

        # IATE kappa fields — only the phase(s) whose pair uses the IATE
        # diameter model carry kappai.<phase>; tutorials ship no kappaDefault.
        if spec.euler_iate_enabled:
            for name in RegionDB.eulerIATEPhases(region):
                fields.append(f"kappai.{name}")

        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "physicalProperties", "momentumTransport"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        for region in spec.regions:
            secondaries = RegionDB.getSecondaryMaterials(region)
            if not secondaries:
                errors.append("Euler-Euler multiphase solver requires at least one secondary material.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        writers = [
            PhasePropertiesEuler(region),
            MomentumTransfer(region),
            HeatTransfer(region)
        ]
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        if reference_pressure_required():
            from foamflow.openfoam.constant.p_ref import PRef
            writers.append(PRef(region))
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        for mid in [primary] + secondaries:
            name = MaterialDB.getOpenfoamName(mid)
            writers.append(PhasePhysicalProperties(region, name, mid))
            # GG-307/343: only MovingPhaseModel builds a momentumTransport
            # model (MovingPhaseModel.C:256-264); a stationary phase gets
            # neither file (v13 bed / boilingBed constant/).
            moving = not _stationaryPhase(region, mid)
            if moving:
                writers.append(MomentumTransportPhase(region, name, mid))
            # thermophysicalTransport.<phase> — raw-driven; emits nothing
            # unless the plan/dialog provides a rawPhaseThermophysicalTransport
            # element for this phase (wallBoiling family).
            from foamflow.openfoam.constant.thermophysical_transport_phase import ThermophysicalTransportPhase
            if moving:
                writers.append(ThermophysicalTransportPhase(region, name))
            # Per-phase combustion chain (bubbleColumnEvaporatingReacting,
            # titaniaSynthesis): combustionProperties.<phase> +
            # chemistryProperties.<phase>. Structured (phaseCombustion/phaseChemistry
            # elements) is preferred; the rawPhase* YAML hooks remain a fallback for
            # phases that still author raw. Each emits nothing when unauthored.
            from foamflow.openfoam.constant.phase_raw_dictionary import PhaseRawDictionary
            from foamflow.openfoam.constant.phase_combustion_properties import (
                PhaseCombustionProperties, PhaseChemistryProperties)
            from foamflow.coredb.coredb import CoreDB as _CoreDB
            _eb = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler'
            _dbr = _CoreDB()
            if _dbr.exists(_eb + '/phaseCombustion'):
                writers.append(PhaseCombustionProperties(region, name))
            else:
                writers.append(PhaseRawDictionary(region, name, 'rawPhaseCombustionProperties', 'combustionProperties'))
            if _dbr.exists(_eb + '/phaseChemistry'):
                _chem = PhaseChemistryProperties(region, name)
            else:
                _chem = PhaseRawDictionary(region, name, 'rawPhaseChemistryProperties', 'chemistryProperties')
            writers.append(_chem)
            # LWB-135 (t189/t190): chemistryProperties.<phase> #includes
            # reactions.<phase>; write it from the inline reaction table.
            if _includesOwnReactions(_chem, name):
                from foamflow.openfoam.constant.reaction_mechanism import ReactionMechanism
                writers.append(ReactionMechanism(region, f'reactions.{name}'))

        # External data files (constant/ tables like pipeBend's
        # initialDistribution.particles, or system/-prefixed utility dicts) —
        # same registry the multicomponent/Xi adapters consume.
        try:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            from foamflow.openfoam.constant.raw_data_file import RawDataFile, external_data_files_as_written
            for role, info in external_data_files_as_written().items():  # LWB-029
                writers.append(RawDataFile(info['src'], info['target'], region))
        except Exception as exc:
            writer_fault('multiphase_euler.writer_objects', exc, dropped=True); logger.debug('no external data files registered', exc_info=True)

        return writers

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        fields = [
            P(reg_prop, time, processor_no, "p"),
            P(reg_prop, time, processor_no, "p_rgh")
        ]

        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)

        # Per-phase velocity overrides (U.<phase>); read once (I1/I7 — keyed on
        # the OpenFOAM phase name). Absent phases fall back to region velocity.
        from foamflow.coredb.initialization_db import InitializationDB
        phase_U = InitializationDB.getVectorFields(region, None)

        for mid in [primary] + secondaries:
            name = MaterialDB.getOpenfoamName(mid)

            # A dispersed granular phase is wall-modelled by kinetic theory, so
            # its nut/alphat are "calculated" at walls rather than carrying an
            # eddy-viscosity wall function (LBend nut.solids vs nut.gas). The
            # writers cannot see the phase mid, so flag it here.
            from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
            try:
                is_granular = _isGranular(region, mid)  # GW.7 PF-42b: the granular block OR the phase's own phasePressure/kineticTheory
            except Exception as exc:
                writer_fault('multiphase_euler.field_objects', exc); logger.debug('granular check failed for phase %s; treating as fluid',
                             name, exc_info=True)
                is_granular = False

            def phase_field(cls_type, *args, **kwargs):
                field_obj = cls_type(reg_prop, time, processor_no, *args, **kwargs)
                field_obj._header['object'] = f"{field_obj._header['object']}.{name}"
                field_obj._granularPhase = is_granular
                return field_obj

            # I2: apply the per-phase U override BEFORE append. I3: internalField,
            # inlet fixedValue, _initialValueByTime and the outlet
            # pressureInletOutletVelocity value all inherit _initialValue.
            # GG-307/342: a stationary phase carries no U / alphat / turbulence.
            moving = not _stationaryPhase(region, mid)
            u_obj = phase_field(U)
            u_override = phase_U.get(f"U.{name}")
            if u_override is not None:
                u_obj._initialValue = u_override
            if moving:
                fields.append(u_obj)

            if True:  # FF-H1350: every phase thermo reads T.<phase> MUST_READ, energy on or off (basicThermo.C:253-262)
                t_obj = phase_field(T)
                # Per-phase initial temperature: a scalar-field init value named
                # T.<phase> (e.g. T.particles=600) overrides the region-wide
                # temperature that T.__init__ read. No schema change needed.
                try:
                    from foamflow.coredb.initialization_db import InitializationDB
                    per_phase_T = InitializationDB.getScalarFields(region, None).get(f"T.{name}")
                    if per_phase_T is not None:
                        t_obj._initialValue = float(per_phase_T)
                    # Internal-field-only override (T.<phase>@internal): initialise the
                    # phase to a different internal temperature than its boundary/outlet
                    # values (fluidisedBed air: internal 600, inlet 300). Kept separate
                    # from _initialValue so inlet/outlet stay at the region/patch value.
                    per_phase_T_int = InitializationDB.getScalarFields(region, None).get(f"T.{name}@internal")
                    if per_phase_T_int is not None:
                        t_obj._internalFieldValue = float(per_phase_T_int)
                except Exception as exc:
                    writer_fault('multiphase_euler.field_objects', exc); logger.debug('no per-phase T init override for %s; keeping region temperature', name, exc_info=True)
                fields.append(t_obj)
                alphat_obj = phase_field(_GranularAlphat if is_granular else Alphat)  # GW.7 PF-42
                try:
                    _aov = InitializationDB.getScalarFields(region, None).get(
                        alphat_obj._header['object'])
                    if _aov is not None:
                        alphat_obj._initialValue = float(_aov)
                except Exception as exc:
                    writer_fault('multiphase_euler.field_objects', exc); logger.debug('no per-phase alphat init override for %s',
                                 alphat_obj._header['object'], exc_info=True)
                if moving and spec.energy_on:
                    fields.append(alphat_obj)

            fields.append(Alpha(reg_prop, time, processor_no, mid))
            if moving:  # FA-RL1-17
                from foamflow.openfoam.constant.momentum_transport_phase import phaseStressFieldObjects
                fields.extend(phaseStressFieldObjects(region, mid, name, reg_prop, time, processor_no))

            # R2-fix C (LWB-026): each phase's own model picks its field set
            for tf_obj in (_phaseTurbulenceFieldObjects(spec, region, mid, name, reg_prop, time, processor_no)
                           if moving else ()):
                if tf_obj._header['object'] != 'alphat':
                    tf_obj._header['object'] = f"{tf_obj._header['object']}.{name}"
                    tf_obj._granularPhase = is_granular
                    # Per-phase turbulence init override: a scalar-field init
                    # value named for the qualified field (k.gas=0.01,
                    # omega.liquid=0.01, nut.liquid=1e-4) replaces the
                    # intensity-derived region value — tutorials pin these
                    # exactly (Grossetete).
                    try:
                        from foamflow.coredb.initialization_db import InitializationDB
                        _tov = InitializationDB.getScalarFields(region, None).get(
                            tf_obj._header['object'])
                        if _tov is not None:
                            tf_obj._initialValue = float(_tov)
                    except Exception as exc:
                        writer_fault('multiphase_euler.field_objects', exc); logger.debug('no per-phase turbulence init override for %s',
                                     tf_obj._header['object'], exc_info=True)
                    fields.append(tf_obj)

            # Kinetic theory: Theta.<phase>
            if spec.euler_kinetic_theory_enabled:
                # Only the granular dispersed phase(s) carry Theta (see
                # required_initial_fields — never Theta.<continuous>).
                from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
                if GranularPhaseConfig.kineticTheoryFor(region, mid) is not None:  # FA-A19-3
                    from foamflow.openfoam.boundary_conditions.euler_fields import ThetaPhaseField
                    fields.append(ThetaPhaseField(reg_prop, time, processor_no, name, mid=mid))

        # Euler mixture turbulence fields (not phase-qualified)
        mix_spec = _mixtureSpec(spec, region)  # WB-008
        if mix_spec is not None:
            from foamflow.openfoam.v13.turbulence_fields import get_euler_mixture_turbulence_field_objects
            fields.extend(get_euler_mixture_turbulence_field_objects(mix_spec, reg_prop, time, processor_no))

        # Phase species: <species>.<phase>. Initial value comes from a
        # scalar-field init override named for the qualified field
        # (air.gas=1, H2O.gas=0 — bubbleColumnEvaporating), default 0.
        if spec.euler_phase_species_enabled:
            from foamflow.openfoam.boundary_conditions.generic_field import SpeciesQualifiedField
            from foamflow.openfoam.boundary_conditions.ydefault import Ydefault
            from foamflow.coredb.initialization_db import InitializationDB
            _sp_inits = InitializationDB.getScalarFields(region, None)
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                species = MaterialDB.getSpecies(mid); _comp = _phaseComposition(region, mid, name, species, _sp_inits) if species else _authoredComposition(region, name, _sp_inits); species = species or {n: n for n in _comp}  # RX2-002; FF-1117c
                for sid, sname in species.items():
                    _iv = _comp.get(sid)
                    fields.append(SpeciesQualifiedField(
                        reg_prop, time, processor_no,
                        species_name=sname, phase_name=name,
                        initial_value=_iv if _iv is not None else 0.0,
                        mixture_mid=mid, specie_mid=sid,
                        primary_mixture=(str(mid) == str(primary))
                    ))
            fields.append(Ydefault(reg_prop, time, processor_no))
            # Reacting phases read a phase-qualified default mass fraction
            # (bubbleColumnEvaporatingReacting: Ydefault.gas; titaniaSynthesis:
            # Ydefault.vapour). Emit one per mixture phase alongside the plain
            # Ydefault — extra files are ignored by non-reacting solvers.
            for mid in [primary] + secondaries:
                if MaterialDB.getSpecies(mid) or _authoredPhaseSpecies(region, MaterialDB.getOpenfoamName(mid))[0]:  # FF-1117c
                    name = MaterialDB.getOpenfoamName(mid)
                    yd = Ydefault(reg_prop, time, processor_no)
                    yd._header['object'] = f'Ydefault.{name}'
                    fields.append(yd)

        # PBE fields
        from foamflow.coredb.coredb import CoreDB
        db_instance = CoreDB()
        pbe_xpath = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler/populationBalance'
        if spec.euler_pbe_enabled:
            from foamflow.openfoam.boundary_conditions.pbe_field import PBEField
            from foamflow.openfoam.boundary_conditions.euler_fields import FPhaseField
            n_groups = int(float(db_instance.getValue(pbe_xpath + '/nGroups') if db_instance.exists(pbe_xpath + '/nGroups') else '5'))
            init_val = float(db_instance.getValue(pbe_xpath + '/initDefaultPhaseDistribution') if db_instance.exists(pbe_xpath + '/initDefaultPhaseDistribution') else '0.0')
            _pbe_inits = InitializationDB.getScalarFields(region, None)
            for mid in secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(PBEField(reg_prop, time, processor_no, f"fDefault.{name}", init_val))
                # Singular f field (f.<phase>)
                # (not written: no v13 multiphaseEuler source reads f.<phase>; no tutorial has it)
                group_init = 1.0 / n_groups if n_groups > 0 else 0.0
                # Per-group init override via scalarFields (wallBoiling
                # tutorials seed a single size group: f7.gas=1). When any
                # group override exists, non-overridden groups default to 0
                # (a distribution is being pinned), else uniform 1/n.
                import re as _re
                _has_ov = any(_re.fullmatch(rf'f\d+\.{_re.escape(name)}', k)
                              for k in _pbe_inits)
                for g in _pbeGroupsWritten(region, name, n_groups):
                    _gv = _pbe_inits.get(f'f{g}.{name}')
                    fields.append(PBEField(
                        reg_prop, time, processor_no, f"f{g}.{name}",
                        float(_gv) if _gv is not None
                        else (0.0 if _has_ov else group_init)))

        # kappaDefault.<phase> — surface-area/volume default for fractal
        # population balances (titaniaSynthesis). Data-driven: emitted only
        # when the plan seeds it via a scalarFields init override.
        try:
            from foamflow.openfoam.boundary_conditions.euler_fields import KappaPhaseField as _KDF
            from foamflow.coredb.initialization_db import InitializationDB as _IDB
            for _k, _v in _IDB.getScalarFields(region, None).items():
                if _k.startswith('kappaDefault.'):
                    _ph = _k.split('.', 1)[1]
                    fields.append(_KDF(reg_prop, time, processor_no,
                                       'kappaDefault', _ph, initial_value=float(_v)))
        except Exception as exc:
            writer_fault('multiphase_euler.field_objects', exc, dropped=True); logger.debug('kappaDefault emission skipped', exc_info=True)

        # IATE / kappa fields — kappai.<phase> for IATE pairs only. Initial
        # value comes from a scalar-field init override (kappai.<phase>) when
        # the plan provides one; the fallback 6/d matches an initial bubble
        # diameter of 1 mm (kappai is the interfacial area concentration —
        # never seed 0, the diameter reconstruction divides by it).
        if spec.euler_iate_enabled:
            from foamflow.openfoam.boundary_conditions.euler_fields import KappaPhaseField
            from foamflow.coredb.initialization_db import InitializationDB
            scalar_inits = InitializationDB.getScalarFields(region, None)
            for name in RegionDB.eulerIATEPhases(region):
                init = scalar_inits.get(f'kappai.{name}')
                init = float(init) if init is not None else 6.0 / 1e-3
                fields.append(KappaPhaseField(reg_prop, time, processor_no,
                                              'kappai', name, initial_value=init))

        return fields

    def total_pressure_bc_fields(self, spec: CaseSpec, region: str) -> dict:
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.material_db import MaterialDB
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        phase = MaterialDB.getOpenfoamName(reg_prop.mid)
        return {
            'U': f'U.{phase}',
            'phi': f'phi.{phase}'
        }

    def required_keywords(self, spec: CaseSpec) -> dict:
        return {
            "constant/phaseProperties": ["phases"],
            "system/fvSolution": ["PIMPLE"]
        }


def _stationaryPhase(region, mid) -> bool:
    """GG-306/307/342/343: the phase is flagged `stationaryPhase` true on a pair
    in which it is dispersed -- the rule PhasePropertiesEuler._is_stationary and
    fv_models_constant._stationary_phase_names apply. Such a phase is written
    as pureStationaryPhaseModel, which carries no momentum equation."""
    from foamflow.coredb.coredb import CoreDB
    db = CoreDB()
    base = (RegionDB.getXPath(region)
            + '/phaseInteractions/interactionModels/eulerEuler/pairs')
    try:
        if not db.exists(base):
            return False
        for pair in db.getElements(base + '/pair'):
            opts = {c.tag.split('}', 1)[-1]: (c.text or '') for c in pair}
            if (opts.get('dispersed', '').strip() == str(mid)
                    and opts.get('stationaryPhase', '').strip().lower() == 'true'):
                return True
    except (LookupError, ValueError, TypeError):
        logger.debug('stationaryPhase lookup failed for %s', mid, exc_info=True)
    # GG-310 follow-up: a solid-material dispersed phase is stationary.
    from foamflow.openfoam.constant.phase_properties_euler import is_solid_material
    return str(mid) != str(RegionDB.getMaterial(region)) and is_solid_material(mid)


def _size_groups_written(region, phase_name, n_groups):
    """LWB-136 (t189/t190 titaniaSynthesis, t191 wallBoilingIATE, t180).

    v13 sizeGroup.C:60-95 reads f<i>.<phase> when the file exists and falls
    back to fDefault.<phase> otherwise. The tutorials ship only the groups
    they seed (titaniaSynthesis: f0.particles; bubblePipe: f0/f2.air1,
    f5.air2) and let fDefault carry the rest -- including its fvModels
    fieldSource entries. Writing every f<i> shadowed fDefault, so the run died
    "Cannot find fieldSource entry ... in 0/f1.<phase>". When any group is
    seeded (a scalarFields override f<i>.<phase>), write only the seeded ones;
    with no override keep the old uniform 1/n distribution, which fDefault
    alone cannot express.
    """
    import re
    from foamflow.coredb.initialization_db import InitializationDB
    inits = InitializationDB.getScalarFields(region, None) or {}
    seeded = sorted(int(m.group(1)) for k in inits
                    for m in [re.fullmatch(rf'f(\d+)\.{re.escape(phase_name)}', k)] if m)
    if not seeded:
        return list(range(n_groups))
    return [g for g in seeded if g < n_groups]


def _phase_turbulence_spec(spec, region, mid):
    """LWB-026: the turbulence fields a phase carries follow ITS model.

    A phase may select its own RAS model (primaryMomentumTransportModel for
    the continuous phase, the pair's momentumTransportModel for a dispersed
    one -- the same selection momentumTransport.<phase> is written from). The
    field list followed the region-wide model, so a kOmegaSST phase under a
    kEpsilon (or laminar) region got no omega.<phase> and v13 died reading
    it. Returns a copy of ``spec`` whose turbulence_model is the phase's
    field family; the region spec when the phase has no RAS selection of its
    own, is granular (kinetic theory governs), or names an unknown family.
    A per-phase ``laminar`` keeps the region list (dropping files is output-
    changing and v13 ignores the extras).
    """
    import copy
    from foamflow.openfoam.v13.turbulence_fields import MODEL_FIELDS_MAP
    try:
        from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
        if str(mid) != str(RegionDB.getMaterial(region)) and \
                GranularPhaseConfig.forDispersedPhase(region, mid) is not None:
            return spec
        from foamflow.openfoam.constant.momentum_transport_phase import MomentumTransportPhase
        sel = MomentumTransportPhase(region, MaterialDB.getOpenfoamName(mid), mid)._phase_structured_turbulence()
    except Exception as exc:
        writer_fault('multiphase_euler._phase_turbulence_spec', exc); logger.debug('per-phase turbulence lookup failed for %s', mid, exc_info=True)
        return spec
    if not sel or sel.get('simulationType') != 'RAS':
        return spec
    model = str((sel.get('RAS') or {}).get('model') or '')
    if model in MODEL_FIELDS_MAP and model != 'laminar':
        key = model
    elif 'kOmega' in model:
        key = 'kOmegaSST'       # kOmegaSSTSato and kin: k, omega, nut
    elif 'psilon' in model:
        key = 'kEpsilon'        # continuousGasKEpsilon, LaheyKEpsilon kin
    else:
        return spec
    if key == getattr(spec, 'turbulence_model', None):
        return spec
    phase_spec = copy.copy(spec)
    phase_spec.turbulence_model = key
    return phase_spec
def phaseTurbulenceModel(region: str, mid, phase_name: str) -> Optional[str]:
    """The RAS/LES model a phase's own momentumTransport.<phase> names, or None.

    R2-fix C (LWB-026/LWB-009, WB-130/147/203/204, GG-486): the 0/ field set
    followed the region-wide model for every phase, so a phase set to
    kOmegaSST / kOmegaSSTSato in the Euler pair dialog got epsilon.<phase>
    and no omega.<phase>, and v13 stopped with "cannot find 0/omega.gas".
    Only a structured or raw per-phase model whose fields are known is
    returned; laminar and kinetic-theory phases keep the region field set
    (extra files are inert, a missing one is fatal).
    """
    from foamflow.openfoam.v13.turbulence_fields import MODEL_FIELDS_MAP
    try:
        from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
        if GranularPhaseConfig.forDispersedPhase(region, mid) is not None:
            return None
        writer = MomentumTransportPhase(region, phase_name, mid)
        data = writer._phase_raw_override()
        if data is None:
            data = writer._phase_structured_turbulence()
    except Exception as exc:  # noqa: BLE001 - fall back to the region model
        writer_fault('multiphase_euler.phaseTurbulenceModel', exc); logger.debug('per-phase turbulence lookup failed for %s', phase_name,
                     exc_info=True)
        return None
    if not isinstance(data, dict):
        return None
    sim = str(data.get('simulationType', '')).strip()
    block = data.get(sim) if sim in ('RAS', 'LES') else None
    model = str(block.get('model', '')).strip() if isinstance(block, dict) else ''
    return model if model in MODEL_FIELDS_MAP and model != 'laminar' else None


def _mixtureKEpsilonPerPhase(region) -> bool:
    """True when a phase's own momentumTransport.<phase> selects
    mixtureKEpsilon (WB-008)."""
    try:
        mids = [RegionDB.getMaterial(region)] + list(RegionDB.getSecondaryMaterials(region))
    except Exception as exc:  # noqa: BLE001
        writer_fault('multiphase_euler._mixtureKEpsilonPerPhase', exc); return False
    return any(phaseTurbulenceModel(region, mid, MaterialDB.getOpenfoamName(mid))
               == 'mixtureKEpsilon' for mid in mids if mid is not None)


def _mixtureSpec(spec, region):
    """The spec to build km / epsilonm from, or None when no mixture model.

    WB-008: a per-phase Turbulence choice of mixtureKEpsilon names the model
    in momentumTransport.<phase> while the region-wide selection (and so
    spec.euler_mixture_turbulence) stays none; km / epsilonm were then never
    written, although the model reads them (v13
    tutorials/multiphaseEuler/bubbleColumn/0 ships km and epsilonm).
    """
    if getattr(spec, 'euler_mixture_turbulence', None) == 'mixtureKEpsilon':
        return spec
    if not _mixtureKEpsilonPerPhase(region):
        return None
    import copy
    mix = copy.copy(spec)
    mix.turbulence_model = 'mixtureKEpsilon'
    return mix


def _phaseTurbulenceFieldNames(spec, region, mid, name) -> List[str]:
    from foamflow.openfoam.v13.turbulence_fields import (
        get_adapter_turbulence_fields, get_turbulence_fields)
    model = phaseTurbulenceModel(region, mid, name)
    if not model:
        return get_adapter_turbulence_fields(spec, region)
    return get_turbulence_fields(model, energy_on=getattr(spec, 'energy_on', False),
                                 compressible=getattr(spec, 'compressible', False))


def _phaseTurbulenceFieldObjects(spec, region, mid, name, reg_prop, time,
                                 processor_no) -> List[Any]:
    from foamflow.openfoam.v13.turbulence_fields import (
        get_adapter_turbulence_field_objects, get_model_turbulence_field_objects)
    model = phaseTurbulenceModel(region, mid, name)
    if not model:
        return get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no)
    return get_model_turbulence_field_objects(model, spec, reg_prop, time, processor_no)


def _includesOwnReactions(chem_writer, phase_name) -> bool:
    """LWB-135. True when this phase's chemistryProperties #includes
    reactions.<phase> and the reactions are authored inline (Species &
    Combustion, mode reactionList or singleReaction). A copied/converted
    mechanism (mode none) arrives through RawDataFile instead."""
    try:
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        mode = SpeciesCombustionModelDB.getReactionMechanismParams().get('mode', 'none')
        if mode not in ('reactionList', 'singleReaction'):
            return False
        chem_writer.build()
        data = chem_writer._data or {}
        inc = getattr(chem_writer, '_include', '') or data.get('#include', '') or ''
        return str(inc).strip().strip('"') == f'reactions.{phase_name}'
    except Exception as exc:  # noqa: BLE001 - nothing authored to include
        writer_fault('multiphase_euler._includesOwnReactions', exc); logger.debug('per-phase reactions include unreadable', exc_info=True)
        return False


def _phaseSizeGroupRange(region, phase_name, n_groups):
    """AUD-128: ``(first, count)`` of the f<i>.<phase> indices.

    v13 numbers size groups across the whole balance: velocityGroup.C:135-147
    builds each group's sizeGroups with sizeGroup::iNew(*this, nSizeGroups()),
    so the second velocity group starts after the first (bubblePipe air1 f0-f4,
    air2 f5-f11; its 0/f5.air2 is air2's FIRST group). ``count`` is the length of
    that phase's own sizeGroups list, not the balance's nGroups. Falls back to
    ``(0, n_groups)`` when the writer cannot say (no PBE, unreadable project)."""
    try:
        from foamflow.openfoam.constant.phase_properties_euler import PhasePropertiesEuler
        data = PhasePropertiesEuler(region).build().asDict()
        first = 0
        for name, phase in data.items():
            vg = phase.get('velocityGroupCoeffs') if isinstance(phase, dict) else None
            if not vg:
                continue
            if name == phase_name:
                return first, (len(vg['sizeGroups']) or n_groups)
            first += len(vg['sizeGroups'])
    except Exception as exc:  # noqa: BLE001 - keep the nGroups count
        writer_fault('multiphase_euler._phaseSizeGroupRange', exc); logger.debug('phase size-group range unavailable for %s', phase_name, exc_info=True)
    return 0, n_groups


def _pbeGroupsWritten(region, phase_name, n_groups) -> List[int]:
    """Size groups that get their own 0/f<i>.<phase> file (R2-fix C, LWB-094).

    v13 sizeGroup::field reads f<i>.<phase> and falls back to
    fDefault.<phase> when the file is absent (multiphaseEuler/
    populationBalance/diameterModels/velocityGroup/sizeGroup/sizeGroup.C
    field(): io.headerOk() ? io : fieldIo(name, -1, ...)). When the user
    pins individual groups (scalar-field init f<i>.<phase>), only those are
    written, as in bubblePipe (f0.air1 f2.air1 f5.air2 + fDefault): writing
    every group produced f1..fN without the fDefault-pattern field sources
    and the run stopped with "Cannot find fieldSource entry for
    massSource_injection in 0/f1.air1". With no pinned group every group is
    written at 1/n, as before.
    """
    import re
    first, n_groups = _phaseSizeGroupRange(region, phase_name, n_groups)
    last = first + n_groups
    try:
        from foamflow.coredb.initialization_db import InitializationDB
        inits = InitializationDB.getScalarFields(region, None)
    except Exception as exc:  # noqa: BLE001 - no init overrides readable
        writer_fault('multiphase_euler._pbeGroupsWritten', exc); logger.debug('PBE init overrides unreadable', exc_info=True)
        inits = {}
    pinned = sorted(
        int(m.group(1)) for k in inits
        for m in [re.fullmatch(rf'f(\d+)\.{re.escape(phase_name)}', k)] if m)
    pinned = [g for g in pinned if first <= g < last]
    return pinned if pinned else list(range(first, last))


def _specieNumber(text):
    """A stored mass fraction as a float; a batch parameter ('$name') or an
    expression stays text (written verbatim, resolved at run time)."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return str(text).strip()


def _phaseComposition(region, mid, phase_name, species, inits) -> dict:
    """RX2-002: initial mass fraction per specie of a mixture phase, {sid: value}.

    1. A scalar-field init override named `<specie>.<phase>` (bubbleColumnEvaporating
       air.gas=1, H2O.gas=0). When the phase has any override, a specie without one
       is 0, as before.
    2. Else the composition the species save stores for this mixture
       (region initialization/initialValues/species/mixture[mid]).
    3. Else the mixture default: its primary specie 1, the others 0 (the seed of
       RegionDB for the region's primary mixture).
    A numeric composition that sums to 0 is a Generate error: v13 stops at
    "Sum of mass fractions is zero" (multicomponentThermo.C:61)."""
    if not species:  # a pure (non-mixture) phase has no Y fields
        return {}
    names = {sid: f'{sname}.{phase_name}' for sid, sname in species.items()}
    if any(inits.get(q) is not None for q in names.values()):
        comp = {sid: (_specieNumber(inits[q]) if inits.get(q) is not None else 0.0)
                for sid, q in names.items()}
        source = 'the <specie>.<phase> initial fields'
    else:
        from foamflow.coredb import coredb as _coredb
        db = _coredb.CoreDB()
        base = (f'/regions/region[name="{region}"]/initialization/initialValues'
                f'/species/mixture[mid="{mid}"]')
        stored = {}
        if db.exists(base):
            for sid in species:
                vp = f'{base}/specie[mid="{sid}"]/value'
                raw = db.getValue(vp) if db.exists(vp) else None
                if raw is not None and str(raw).strip() != '':
                    stored[sid] = _specieNumber(raw)
        if stored:
            comp = {sid: stored.get(sid, 0.0) for sid in species}
            source = 'the stored initial composition (Species, Initial Values)'
        else:
            primary = str(MaterialDB.getPrimarySpecie(mid) or '')
            comp = {sid: (1.0 if str(sid) == primary else 0.0) for sid in species}
            source = 'the mixture default (primary specie 1)'
    numbers = [v for v in comp.values() if isinstance(v, float)]
    if comp and len(numbers) == len(comp) and sum(numbers) <= 0.0:
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().error(
            f'multiphaseEuler phase {phase_name}: the initial mass fractions from {source} sum to 0; '
            f'v13 stops at "Sum of mass fractions is zero" (multicomponentThermo.C:61). '
            f'Set a non-zero initial composition for this mixture in Species (Initial Values) '
            f'or a <specie>.{phase_name} initial field.')
    return comp


# T9-P2 (owner, 2026-11-24): the Species & Combustion combustion model on a multiphaseEuler case is written
# for the reacting phase (constant/phase_combustion_properties.py model_phase_writers: combustionProperties.
# <phase>, chemistryProperties.<phase>, reactions.<phase>, as tutorials bubbleColumnEvaporatingReacting and
# titaniaSynthesis). Wrapped here so no cited line above moves.
_writer_objects_before_t9_p2 = MultiphaseEulerAdapter.writer_objects
_required_constant_files_before_t9_p2 = MultiphaseEulerAdapter.required_constant_files


def _writer_objects_t9_p2(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
    writers = _writer_objects_before_t9_p2(self, spec, region)
    from foamflow.openfoam.constant.phase_combustion_properties import model_phase_writers
    return writers + model_phase_writers(region)


def _required_constant_files_t9_p2(self, spec: CaseSpec) -> List[str]:
    files = _required_constant_files_before_t9_p2(self, spec)
    from foamflow.openfoam.constant.phase_combustion_properties import model_phase_files
    for region in spec.regions:
        files += [f for f in model_phase_files(region) if f not in files]
    return files


MultiphaseEulerAdapter.writer_objects = _writer_objects_t9_p2
MultiphaseEulerAdapter.required_constant_files = _required_constant_files_t9_p2


# ---- FF-0882: constant/hRef (multiphaseEuler.C:164 builds buoyancy; buoyancy.C:48-58 reads hRef, default 0) -------------------
_euler_writer_objects_before_ff0882 = MultiphaseEulerAdapter.writer_objects
_euler_required_constant_files_before_ff0882 = MultiphaseEulerAdapter.required_constant_files


def _euler_writer_objects_href(self, spec, region):
    from foamflow.openfoam.v13.adapters import base as _base
    return list(_euler_writer_objects_before_ff0882(self, spec, region)) + _base.multiphase_href_writers(region)


def _euler_required_constant_files_href(self, spec):
    from foamflow.openfoam.v13.adapters import base as _base
    return list(_euler_required_constant_files_before_ff0882(self, spec)) + (
        ['hRef'] if _base.multiphase_href_written() else [])


_euler_writer_objects_href.__wrapped__ = MultiphaseEulerAdapter.writer_objects
_euler_required_constant_files_href.__wrapped__ = MultiphaseEulerAdapter.required_constant_files
MultiphaseEulerAdapter.writer_objects = _euler_writer_objects_href
MultiphaseEulerAdapter.required_constant_files = _euler_required_constant_files_href


# ---- GW.7 PF-42 (FF-0970): a granular phase's own fields, whatever the region model -------------------------------------
# Its momentumTransport.<phase> is RAS phasePressure or kineticTheory, eddy-viscosity models that read nut MUST_READ
# (v13 eddyViscosity.C:56-63); its RAS thermophysical transport (eddyDiffusivity) reads alphat.<phase>. The phase took the
# REGION field set, so a laminar region gave it neither (fluidisedBedLaminar, titaniaSynthesis: nut.particles and
# alphat.particles, uniform 0, calculated). The writers below drop the region-laminar gate; their walls are already
# "calculated" for a granular phase (Nut._constructWallNut, Alphat._constructWallAlphat).
from foamflow.openfoam.boundary_conditions.nut import Nut as _Nut  # noqa: E402


def _granularBody(obj):
    obj._data = None
    if obj._region.isFluid():
        obj._data = {'dimensions': obj.DIMENSIONS, 'internalField': ('uniform', obj._initialValue),
                     'boundaryField': obj._constructBoundaryField()}
    return obj


class _GranularNut(_Nut):
    """nut.<granular phase>: written in a laminar region too; uniform 0 as the tutorials ship it."""
    _granularPhase = True

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo)
        self._initialValue = 0

    def build0(self):
        return _granularBody(self)


class _GranularAlphat(Alphat):
    """alphat.<granular phase>: written in a laminar region too."""
    _granularPhase = True

    def build0(self):
        return _granularBody(self)


def _isGranular(region, mid) -> bool:
    from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
    try:
        return GranularPhaseConfig.forDispersedPhase(region, mid) is not None
    except Exception as exc:  # noqa: BLE001
        writer_fault('multiphase_euler._isGranular', exc); return False


_phaseTurbulenceFieldNames_before_pf42 = _phaseTurbulenceFieldNames
_phaseTurbulenceFieldObjects_before_pf42 = _phaseTurbulenceFieldObjects


def _phaseTurbulenceFieldNames(spec, region, mid, name) -> List[str]:  # noqa: F811
    names = list(_phaseTurbulenceFieldNames_before_pf42(spec, region, mid, name))
    return names + ['nut'] if _isGranular(region, mid) and 'nut' not in names else names


def _phaseTurbulenceFieldObjects(spec, region, mid, name, reg_prop, time, processor_no) -> List[Any]:  # noqa: F811
    objs = list(_phaseTurbulenceFieldObjects_before_pf42(spec, region, mid, name, reg_prop, time, processor_no))
    if _isGranular(region, mid) and not any(o._header['object'] == 'nut' and o.build0() is not None for o in objs):
        objs = [o for o in objs if o._header['object'] != 'nut'] + [_GranularNut(reg_prop, time, processor_no)]
    return objs

# ---- GW.7 PF-42b (FF-0970 amendment): a phase is granular by its own momentumTransport selection too ---------------------
# fluidisedBedLaminar and titaniaSynthesisSurface select RAS phasePressure for particles through the Euler pair's
# momentumTransportModel (momentumTransport.particles: RAS { model phasePressure; }), not through the pair's granular
# block, so the PF-42 rule (granular block only) wrote neither nut.particles nor alphat.particles (replay f28, tests 182
# and 190). v13 phasePressureModel and kineticTheoryModel are both eddyViscosity models (nut MUST_READ).
_GRANULAR_PHASE_MODELS = ('phasePressure', 'kineticTheory')


def _isGranular(region, mid) -> bool:  # noqa: F811
    from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
    try:
        if GranularPhaseConfig.forDispersedPhase(region, mid) is not None:
            return True
        writer = MomentumTransportPhase(region, MaterialDB.getOpenfoamName(mid), mid)
        data = writer._phase_raw_override()
        if data is None:
            data = writer._phase_structured_turbulence()
        block = data.get('RAS') if isinstance(data, dict) and data.get('simulationType') == 'RAS' else None
        return isinstance(block, dict) and str(block.get('model', '')).strip() in _GRANULAR_PHASE_MODELS
    except Exception as exc:  # noqa: BLE001
        writer_fault('multiphase_euler._isGranular', exc); return False



# FF-1117c (R11.15 t1, D-YLIQ; appended so no cited line moves, FF-H712). A phase whose base material is pure but
# whose authored per-phase thermo is a multicomponentMixture (the dissolving liquid of
# bubbleColumnEvaporatingDissolving: physicalProperties.liquid species (air water), defaultSpecie water) is written as
# multicomponentPhaseModel (phase_properties_euler._thermo_is_multicomponent), so v13 reads one Y field per specie,
# <specie>.<phase>, falling back to Ydefault.<phase> (multicomponentThermo.C:140-157). The species fields came only
# from the material's own species, so the liquid got none and the run stopped at "cannot find 0/Ydefault.liquid"
# (test_176). The authored thermo's species list now writes them, with the tutorial's composition: a
# `<specie>.<phase>` initial-field override when the phase has one, else defaultSpecie 1 and the others 0
# (bubbleColumnEvaporatingDissolving/0/water.liquid uniform 1, 0/air.liquid uniform 0).
def _authoredPhaseSpecies(region, phase_name):
    """(species, defaultSpecie) of the phase's authored multicomponent thermo; ([], '') when none."""
    try:
        import yaml
        from foamflow.coredb.coredb import CoreDB
        from foamflow.coredb.region_db import RegionDB
        db = CoreDB()
        xp = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler/structuredPhasePhysicalProperties'
        if not db.exists(xp):
            return [], ''
        for el in db.getElements(xp):
            if el.get('phase') != phase_name or not (el.text or '').strip():
                continue
            data = yaml.safe_load(el.text)
            if not isinstance(data, dict) or (data.get('thermoType') or {}).get('mixture') != 'multicomponentMixture':
                continue
            species = [str(s) for s in (data.get('species') or [])]
            return species, str(data.get('defaultSpecie') or (species[0] if species else ''))
    except Exception as exc:  # noqa: BLE001
        writer_fault('multiphase_euler._authoredPhaseSpecies', exc)
    return [], ''


def _authoredComposition(region, phase_name, inits) -> dict:
    """{specie: initial mass fraction} for a phase whose species come from its authored thermo."""
    species, default = _authoredPhaseSpecies(region, phase_name)
    if not species:
        return {}
    named = {s: inits.get(f'{s}.{phase_name}') for s in species}
    if any(v is not None for v in named.values()):
        return {s: (_specieNumber(v) if v is not None else 0.0) for s, v in named.items()}
    return {s: (1.0 if s == default else 0.0) for s in species}
