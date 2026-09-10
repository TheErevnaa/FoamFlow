# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
from foamflow.openfoam.constant.species_thermo import SpeciesThermo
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
        files = ["physicalProperties", "momentumTransport", "speciesThermo"]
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
        except Exception:
            pass
        if reference_pressure_required():
            # Buoyant (p_rgh) cases and elevated-reference compressible cases
            # (e.g. reverseBurner at 10 bar, g=0) read the reference from
            # constant/pRef.
            files.append("pRef")

        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        # Determine pressure field mode. p_rgh cases carry BOTH p and p_rgh
        # (e.g. reverseBurner ships 0/gas/p and 0/gas/p_rgh): the split field is
        # solved and p is the calculated static pressure. The Foundation-v13
        # multicomponentFluid module also constructs p unconditionally in
        # ph_rgh mode (smallPoolFire2D ships both).
        pressure_field = spec.buoyant_pressure_mode  # 'p', 'p_rgh', or 'ph_rgh'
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
            fields = ["U", "p", "p_rgh", "ph_rgh", "T", "alphat"]
        elif pressure_field == "p_rgh":
            fields = ["U", "p", "p_rgh", "T", "alphat"]
        else:
            fields = ["U", pressure_field, "T", "alphat"]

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
            from foamflow.base.model.model import DPMDevolatilisationModel, DPMSurfaceReactionModel
            if props.combustion.devolatilisationModel == DPMDevolatilisationModel.NONE:
                errors.append("Combusting DPM requires a devolatilisation model.")
            if props.combustion.surfaceReactionModel == DPMSurfaceReactionModel.NONE:
                errors.append("Combusting DPM requires a surface reaction model.")

        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        writers = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region),
            SpeciesThermo(region)
        ]
        # Only write thermophysicalTransport when explicit mode is selected
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        if params.get('thermophysicalTransportMode', 'openfoamDefault') == 'explicit':
            writers.append(ThermophysicalTransport(region))

        if reference_pressure_required():
            from foamflow.openfoam.constant.p_ref import PRef
            writers.append(PRef(region))

        if spec.buoyant_pressure_mode in ('p_rgh', 'ph_rgh'):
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
        except Exception:
            pass  # Reaction mechanism section may not exist

        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.constant.raw_data_file import RawDataFile
        for role, info in SpeciesCombustionModelDB.getExternalDataFiles().items():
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
        pressure_field = spec.buoyant_pressure_mode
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
            Alphat(reg_prop, time, processor_no),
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
