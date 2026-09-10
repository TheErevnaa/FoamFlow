# -*- coding: utf-8 -*-
from typing import List, Optional, Any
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
                files.append(f"momentumTransport.{name}")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["p", "p_rgh"]
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        all_mids = [primary] + secondaries
        for mid in all_mids:
            name = MaterialDB.getOpenfoamName(mid)
            fields.append(f"U.{name}")
            if spec.energy_on:
                fields.append(f"T.{name}")
                fields.append(f"alphat.{name}")
            
            fields.append(f"alpha.{name}")

            from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
            for tf in get_adapter_turbulence_fields(spec, region):
                if tf != 'alphat':
                    fields.append(f"{tf}.{name}")

            # Kinetic theory: Theta.<phase> — ONLY for the granular dispersed
            # phase(s). Emitting Theta for every phase over-authors (tutorials
            # ship Theta.particles, never Theta.air).
            if spec.euler_kinetic_theory_enabled:
                from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
                if GranularPhaseConfig.forDispersedPhase(region, mid) is not None:
                    fields.append(f"Theta.{name}")

        # Euler mixture turbulence fields (not phase-qualified)
        if spec.euler_mixture_turbulence == 'mixtureKEpsilon':
            fields.extend(['km', 'epsilonm'])

        # Phase species pattern: <species>.<phase> — any phase (primary or
        # secondary) that is a mixture material carries per-specie fields
        # (bubbleColumnEvaporatingDissolving: multicomponent liquid primary).
        if spec.euler_phase_species_enabled:
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                species = MaterialDB.getSpecies(mid)
                for sid, sname in species.items():
                    fields.append(f"{sname}.{name}")
            # Ydefault for Euler species cases (+ phase-qualified for
            # reacting phases)
            fields.append("Ydefault")
            for mid in [primary] + secondaries:
                if MaterialDB.getSpecies(mid):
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
                fields.append(f"f.{name}")  # singular f field
                for g in range(n_groups):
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
            writers.append(MomentumTransportPhase(region, name, mid))
            # thermophysicalTransport.<phase> — raw-driven; emits nothing
            # unless the plan/dialog provides a rawPhaseThermophysicalTransport
            # element for this phase (wallBoiling family).
            from foamflow.openfoam.constant.thermophysical_transport_phase import ThermophysicalTransportPhase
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
                writers.append(PhaseChemistryProperties(region, name))
            else:
                writers.append(PhaseRawDictionary(region, name, 'rawPhaseChemistryProperties', 'chemistryProperties'))

        # External data files (constant/ tables like pipeBend's
        # initialDistribution.particles, or system/-prefixed utility dicts) —
        # same registry the multicomponent/Xi adapters consume.
        try:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            from foamflow.openfoam.constant.raw_data_file import RawDataFile
            for role, info in SpeciesCombustionModelDB.getExternalDataFiles().items():
                writers.append(RawDataFile(info['src'], info['target'], region))
        except Exception:
            logger.debug('no external data files registered', exc_info=True)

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
                is_granular = GranularPhaseConfig.forDispersedPhase(region, mid) is not None
            except Exception:
                logger.debug('granular check failed for phase %s; treating as fluid',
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
            u_obj = phase_field(U)
            u_override = phase_U.get(f"U.{name}")
            if u_override is not None:
                u_obj._initialValue = u_override
            fields.append(u_obj)

            if spec.energy_on:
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
                except Exception:
                    logger.debug('no per-phase T init override for %s; keeping region temperature', name, exc_info=True)
                fields.append(t_obj)
                alphat_obj = phase_field(Alphat)
                try:
                    _aov = InitializationDB.getScalarFields(region, None).get(
                        alphat_obj._header['object'])
                    if _aov is not None:
                        alphat_obj._initialValue = float(_aov)
                except Exception:
                    logger.debug('no per-phase alphat init override for %s',
                                 alphat_obj._header['object'], exc_info=True)
                fields.append(alphat_obj)

            fields.append(Alpha(reg_prop, time, processor_no, mid))

            from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
            for tf_obj in get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no):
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
                    except Exception:
                        logger.debug('no per-phase turbulence init override for %s',
                                     tf_obj._header['object'], exc_info=True)
                    fields.append(tf_obj)

            # Kinetic theory: Theta.<phase>
            if spec.euler_kinetic_theory_enabled:
                # Only the granular dispersed phase(s) carry Theta (see
                # required_initial_fields — never Theta.<continuous>).
                from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
                if GranularPhaseConfig.forDispersedPhase(region, mid) is not None:
                    from foamflow.openfoam.boundary_conditions.euler_fields import ThetaPhaseField
                    fields.append(ThetaPhaseField(reg_prop, time, processor_no, name, mid=mid))

        # Euler mixture turbulence fields (not phase-qualified)
        if spec.euler_mixture_turbulence == 'mixtureKEpsilon':
            from foamflow.openfoam.v13.turbulence_fields import get_euler_mixture_turbulence_field_objects
            fields.extend(get_euler_mixture_turbulence_field_objects(spec, reg_prop, time, processor_no))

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
                species = MaterialDB.getSpecies(mid)
                for sid, sname in species.items():
                    _iv = _sp_inits.get(f'{sname}.{name}')
                    fields.append(SpeciesQualifiedField(
                        reg_prop, time, processor_no,
                        species_name=sname, phase_name=name,
                        initial_value=float(_iv) if _iv is not None else 0.0,
                        mixture_mid=mid, specie_mid=sid,
                        primary_mixture=(str(mid) == str(primary))
                    ))
            fields.append(Ydefault(reg_prop, time, processor_no))
            # Reacting phases read a phase-qualified default mass fraction
            # (bubbleColumnEvaporatingReacting: Ydefault.gas; titaniaSynthesis:
            # Ydefault.vapour). Emit one per mixture phase alongside the plain
            # Ydefault — extra files are ignored by non-reacting solvers.
            for mid in [primary] + secondaries:
                if MaterialDB.getSpecies(mid):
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
                fields.append(FPhaseField(reg_prop, time, processor_no, name, init_val))
                group_init = 1.0 / n_groups if n_groups > 0 else 0.0
                # Per-group init override via scalarFields (wallBoiling
                # tutorials seed a single size group: f7.gas=1). When any
                # group override exists, non-overridden groups default to 0
                # (a distribution is being pinned), else uniform 1/n.
                import re as _re
                _has_ov = any(_re.fullmatch(rf'f\d+\.{_re.escape(name)}', k)
                              for k in _pbe_inits)
                for g in range(n_groups):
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
        except Exception:
            logger.debug('kappaDefault emission skipped', exc_info=True)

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
