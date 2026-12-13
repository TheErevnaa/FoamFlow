# -*- coding: utf-8 -*-
from typing import List, Optional, Any; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.specie import Specie
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.base.model.DPM_model import DPMModelManager

class MulticomponentFluidAdapter(SolverFamilyAdapter):
    """Adapter for multicomponentFluid (species, combustion, DPM cloud) cases."""

    def __init__(self, family_key: str):
        self._family_key = family_key

    @property
    def family_key(self) -> str:
        return self._family_key

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        # FA-RD-19: no v13 reader opens constant/speciesThermo; the specie
        # thermo is read from physicalProperties (basicThermo.C:310).
        files = ["physicalProperties", "momentumTransport"]
        # Only require thermophysicalTransport when explicit mode is selected
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        if params.get('thermophysicalTransportMode', 'openfoamDefault') == 'explicit':
            files.append("thermophysicalTransport")
        if spec.combustion_model not in ("none", "off", "premixed"):
            files.append("combustionProperties")
            # Only finite-rate (ODE) chemistry models carry chemistryProperties,
            # and only in a workflow this product can fill the dictionary for.
            # Single-step / mixture-fraction models (infinitelyFastChemistry,
            # diffusion, FSD) must not — OpenFOAM would build a chemistry model
            # and abort looking for reaction data. FF-0037 + FF-0047: the
            # question is put to the model that actually runs (a zoneCombustion
            # wrapper resolves to its child) and to the workflow that decides
            # the file's CONTENTS, so the two gates cannot disagree.
            from foamflow.openfoam.v13.combustion_registry import (
                case_needs_chemistry_properties)
            if case_needs_chemistry_properties(spec.combustion_model):
                files.append("chemistryProperties")

        # Require reaction file when mechanism generates it
        try:
            mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
            if mech_params.get('mode', 'none') in ('singleReaction', 'reactionList'):
                target = mech_params.get('targetFile', 'reactions')
                if target not in files:
                    files.append(target)
        except Exception as exc:
            writer_fault('multicomponent_fluid.required_constant_files', exc)
        if reference_pressure_required():
            # Buoyant (p_rgh) cases and elevated-reference compressible cases
            # (e.g. reverseBurner at 10 bar, g=0) read the reference from
            # constant/pRef.
            files.append("pRef")

        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        # Determine pressure field mode. p_rgh cases carry BOTH p and p_rgh
        # (e.g. reverseBurner ships 0/gas/p and 0/gas/p_rgh): the split field is
        # solved and p is the calculated static pressure. The Foundation-v13
        # multicomponentFluid module also constructs p unconditionally in
        # ph_rgh mode (smallPoolFire2D ships both).
        pressure_field = __import__('foamflow.openfoam.v13.pressure_formulation', fromlist=['x']).pressure_formulation(spec=spec, module='multicomponentFluid').replace('p+buoyancyForce', 'p')  # T8-S2 D7: one rule (gravity -> p_rgh, SP-003)
        try:
            from foamflow.coredb.coredb import CoreDB
            live_mode = CoreDB().getValue('/models/pressureMode')
            if pressure_field == 'p' and live_mode in ('p_rgh', 'ph_rgh'):
                pressure_field = live_mode
        except (AssertionError, LookupError, ValueError, TypeError):
            pass
        if pressure_field == "ph_rgh":
            # ph_rgh is the hydrostatic companion read by
            # prghTotalHydrostaticPressure; the solver still advances p_rgh.
            fields = ["U", "p", "p_rgh", "ph_rgh", "T"]
        elif pressure_field == "p_rgh":
            fields = ["U", "p", "p_rgh", "T"]
        else:
            fields = ["U", pressure_field, "T"]

        primary = RegionDB.getMaterial(region)
        species = MaterialDB.getSpecies(primary)
        for specie_id, name in species.items():
            fields.append(name)

        # Ydefault for species/combustion cases
        if spec.species_on or spec.combustion_model not in ("none", "off"):
            fields.append("Ydefault")

        # FSD combustion field
        if spec.fsd_model_enabled:
            fields.append("FSDomega")

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.combustion_model not in ("none", "off", "premixed"):
            if not spec.compressible:
                errors.append("OpenFOAM v13 reacting combustion requires compressible flow.")
            if not spec.energy_on:
                errors.append("OpenFOAM v13 reacting combustion requires the energy equation.")
            if not spec.species_on:
                errors.append("OpenFOAM v13 reacting combustion requires species transport / mixture material setup.")
            for region in spec.fluid_regions:
                if not spec.species_by_region.get(region):
                    errors.append(
                        f'Reacting combustion requires carrier region "{region}" to use a mixture with species.'
                    )
            if spec.combustion_model == "zoneCombustion":
                from foamflow.coredb.coredb import CoreDB
                zone = CoreDB().getValue('/models/combustionModels/zoneCombustion/cellZone')
                if not zone.strip():
                    errors.append("zoneCombustion requires a cell zone.")
        errors.extend(self._requiredSpecieErrors(spec))  # FF-0042 (method at the end of the class)
        if spec.dpm_type == 'none':
            return errors

        props = DPMModelManager.properties()
        injections = DPMModelManager.injections()

        # Injections may be authored globally (legacy) or per-cloud (each cloud
        # injects its own parcels, e.g. the coal/limestone clouds of a multi-cloud
        # carrier case). Either satisfies the "needs an injection" requirement.
        has_injection = bool(injections) or any(
            getattr(c, 'injections', None) for c in props.clouds)
        if not has_injection:
            errors.append("DPM requires at least one injection before case generation.")

        if not spec.fluid_regions:
            errors.append("DPM requires at least one fluid carrier region.")

        for region in spec.fluid_regions:
            primary = RegionDB.getMaterial(region)
            if spec.dpm_type in ("droplet", "combusting") and MaterialDB.getType(primary).value != "mixture":
                errors.append(
                    f'DPM {spec.dpm_type} requires carrier region "{region}" to use a mixture material.'
                )

        if spec.dpm_type == "inert" and not props.inert.inertParticle:
            errors.append("Inert DPM requires an inert particle material.")

        if spec.dpm_type in ("droplet", "combusting") and not props.droplet.composition:
            errors.append(f"DPM {spec.dpm_type} requires at least one droplet composition component.")

        if spec.dpm_type == "combusting":
            # T8-S10 RX2-014: read each combusting cloud's own models
            # (lagrangian_models); the legacy case-level props.combustion is
            # always none, so the old check warned although the models were set.
            # Method at the end of the class (cited lines below stay in place).
            errors.extend(self._combustingCloudErrors(props))

        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        writers = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region),
        ]
        # Only write thermophysicalTransport when explicit mode is selected
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        if _transport_file_written(region):  # RX1-010: one rule (validation/species_transport_rules.py)
            writers.append(ThermophysicalTransport(region))

        if reference_pressure_required():
            from foamflow.openfoam.constant.p_ref import PRef
            writers.append(PRef(region))

        if __import__('foamflow.openfoam.v13.pressure_formulation', fromlist=['writes_href']).writes_href(spec=spec, module='multicomponentFluid'):  # T8-S2 D7 (buoyancy.C:48-58)
            from foamflow.openfoam.constant.h_ref import HRef
            writers.append(HRef(region))

        if spec.combustion_model not in ("none", "off", "premixed"):
            from foamflow.openfoam.constant.combustion_properties import CombustionProperties
            writers.append(CombustionProperties(region))
            # chemistryProperties only for finite-rate (ODE) chemistry models,
            # and only in a chemistry workflow -- the same predicate
            # `required_constant_files` uses, so the file the case is checked
            # for and the file it is given are decided by one rule
            # (FF-0037, FF-0047).
            from foamflow.openfoam.v13.combustion_registry import (
                case_needs_chemistry_properties)
            if case_needs_chemistry_properties(spec.combustion_model):
                from foamflow.openfoam.constant.chemistry_properties import ChemistryProperties
                writers.append(ChemistryProperties(region))

        # Add reaction mechanism writer when configured
        try:
            mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
            mech_mode = mech_params.get('mode', 'none')
            if mech_mode in ('singleReaction', 'reactionList'):
                from foamflow.openfoam.constant.reaction_mechanism import ReactionMechanism
                target = mech_params.get('targetFile', 'reactions')
                writers.append(ReactionMechanism(region, target_name=target))
        except Exception as exc:
            writer_fault('multicomponent_fluid.writer_objects', exc)  # Reaction mechanism section may not exist

        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.constant.raw_data_file import RawDataFile, external_data_files_as_written
        for role, info in external_data_files_as_written().items():  # LWB-029
            writers.append(RawDataFile(info['src'], info['target'], region))

        # Radiation (constant/radiationProperties) — the same cross-physics helper
        # FluidAdapter uses; self-gates on ModelsDB.isRadiationModelOn(), so
        # non-radiation multicomponent cases (e.g. counterFlowFlame) are unaffected.
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects
        writers.extend(radiation_writer_objects(spec, region))

        return writers

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
        
        # Determine pressure field mode. p_rgh cases author BOTH p (calculated
        # static pressure) and p_rgh (solved) — mirrors FluidAdapter and matches
        # the reference (reverseBurner ships 0/gas/p and 0/gas/p_rgh). 'p' and
        # ph_rgh follows the same static-pressure rule: the module constructs
        # p before it reads the hydrostatic split field.
        pressure_field = __import__('foamflow.openfoam.v13.pressure_formulation', fromlist=['x']).pressure_formulation(spec=spec, module='multicomponentFluid').replace('p+buoyancyForce', 'p')  # T8-S2 D7: one rule (gravity -> p_rgh, SP-003)
        try:
            from foamflow.coredb.coredb import CoreDB
            live_mode = CoreDB().getValue('/models/pressureMode')
            if pressure_field == 'p' and live_mode in ('p_rgh', 'ph_rgh'):
                pressure_field = live_mode
        except (AssertionError, LookupError, ValueError, TypeError):
            pass

        if pressure_field == "ph_rgh":
            pressure_objs = [
                P(reg_prop, time, processor_no, "p"),
                P(reg_prop, time, processor_no, "p_rgh"),
                P(reg_prop, time, processor_no, "ph_rgh"),
            ]
        elif pressure_field == "p_rgh":
            pressure_objs = [
                P(reg_prop, time, processor_no, "p"),
                P(reg_prop, time, processor_no, "p_rgh"),
            ]
        else:
            pressure_objs = [P(reg_prop, time, processor_no, pressure_field)]

        fields = [
            U(reg_prop, time, processor_no),
            *pressure_objs,
            T(reg_prop, time, processor_no),
            # FF-0884: alphat only through get_adapter_turbulence_field_objects (it was written twice)
            PointDisplacement(reg_prop, time, processor_no)
        ]

        primary = RegionDB.getMaterial(region)
        species = MaterialDB.getSpecies(primary)
        for specie_id, name in species.items():
            spec_obj = Specie(reg_prop, time, processor_no, specie_id, name)
            fields.append(spec_obj)

        # Ydefault for species/combustion cases
        if spec.species_on or spec.combustion_model not in ("none", "off"):
            from foamflow.openfoam.boundary_conditions.ydefault import Ydefault
            fields.append(Ydefault(reg_prop, time, processor_no))

        # FSD combustion field
        if spec.fsd_model_enabled:
            from foamflow.openfoam.boundary_conditions.combustion_fields import FSDomega
            fields.append(FSDomega(reg_prop, time, processor_no))

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        fields.extend(get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no))

        # Radiation fields (0/G or 0/IDefault + ILambda*) when radiation is enabled —
        # same cross-physics helper as FluidAdapter; self-gates on radiation.
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_field_objects
        fields.extend(radiation_field_objects(spec, region, time, processor_no))
        return fields

    # -- b25-salvage: FF-0042 re-landed from e9044cce. It stood inline in
    # `validate`; it is a method here, appended at the end of the class and
    # called from one existing blank line, so that no line the register
    # cites moves.
    def _requiredSpecieErrors(self, spec: CaseSpec) -> List[str]:
        """FF-0042. Three of the offered models are v13's derivations of
        `singleStepCombustion`, which looks the oxidiser up by the literal
        name "O2" with an unguarded HashTable lookup
        (singleStepCombustion.C:60, :261). The names are declared in
        openfoam_v13_combustion_models.yaml as `specie:` tokens so this
        loop does not know which model it is guarding, and
        `required_species` resolves a zoneCombustion child first.
        CaseGenerator._validate carries the same requirement with the
        message the user reads; this arm is what greys the Initialize
        button out, and both read the one declaration."""
        errors = []
        if spec.combustion_model in ("none", "off", "premixed"):
            return errors
        from foamflow.openfoam.v13.combustion_registry import (
            required_species,
        )

        for specie in required_species(spec.combustion_model):
            for region in spec.fluid_regions:
                present = spec.species_by_region.get(region) or []
                if present and specie not in present:
                    errors.append(
                        f'The "{spec.combustion_model}" combustion model '
                        f'requires a '
                        f'specie named exactly "{specie}"; region '
                        f'"{region}" has '
                        f'{", ".join(present)}. OpenFOAM v13 looks it up '
                        f'by that '
                        f'name and stops if it is absent.'
                    )
        return errors

    @staticmethod
    def _combustingCloudErrors(props) -> List[str]:
        """T8-S10 RX2-014: a reactingMulticomponentParcel cloud (the cloud type
        that makes the DPM 'combusting') without a devolatilisation or surface
        reaction model of its own; 'none' or unset counts as none."""
        errors = []
        for cloud in getattr(props, 'clouds', None) or []:
            if cloud.cloud_type != 'reactingMulticomponentParcel':
                continue
            lm = getattr(cloud, 'lagrangian_models', None) or {}
            for key, label in (('devolatilisation', 'a devolatilisation model'),
                               ('surfaceReaction', 'a surface reaction model')):
                if str(lm.get(key) or 'none').strip() in ('', 'none'):
                    errors.append(f"Combusting DPM cloud '{cloud.name}' requires {label}.")
        return errors


# RX1-010 (T8-S9): whether constant/thermophysicalTransport is written is one
# decision for every adapter (a mixture region only in explicit mode).
from foamflow.openfoam.validation.species_transport_rules import file_written as _transport_file_written  # noqa: E402,F401


# ---- FF-0890 (MRMP lane Z): the manifest lists what the writers emit -------------------------------------------
# writer_objects() writes constant/hRef when writes_href holds; the manifest now lists the same
# names under the same predicates, so the manifest check (base.py) and the field list see them. hRef is read
# READ_IF_PRESENT (buoyancy.C:48-58) and ph_rgh by hydrostaticInitialisation (hydrostaticInitialisation.C:51-66).
_required_constant_files_before_ff0890 = MulticomponentFluidAdapter.required_constant_files


def _required_constant_files_ff0890(self, spec):
    files = list(_required_constant_files_before_ff0890(self, spec))
    from foamflow.openfoam.v13.pressure_formulation import writes_href
    if 'hRef' not in files and writes_href(spec=spec, module='multicomponentFluid'):
        files.append('hRef')
    return files


_required_constant_files_ff0890.__wrapped__ = _required_constant_files_before_ff0890
MulticomponentFluidAdapter.required_constant_files = _required_constant_files_ff0890
