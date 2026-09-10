# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.openfoam.boundary_conditions.generic_field import PhaseQualifiedField
from foamflow.openfoam.v13.field_conventions import (
    POROUS_SOLID_PHASE_NAME,
    POROUS_SOLID_T_FIELD,
)
from foamflow.coredb.coredb_reader import CoreDBReader

class FluidAdapter(SolverFamilyAdapter):
    @property
    def family_key(self) -> str:
        return "compressible_single_phase"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        files = ["physicalProperties", "momentumTransport", "thermophysicalTransport"]
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        if reference_pressure_required():
            # Buoyant (p_rgh) cases and elevated-reference compressible cases
            # (e.g. reverseBurner at 10 bar) read the reference from constant/pRef.
            files.append("pRef")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        from foamflow.openfoam.v13.adapters.base import gravity_enabled
        # p_rgh only for gravity-driven (buoyant) cases: its presence alone
        # switches the OF13 'fluid' module to the buoyant formulation.
        fields = ["U", "p", "T", "alphat"]
        if gravity_enabled():
            fields.insert(2, "p_rgh")
        # Porous non-LTE: solid matrix temperature field T.solid
        # Evidence: tutorials/fluid/blockedChannel/0/T.solid (foamRun + fluid)
        # Gate: /models/solidPhaseTemperature/enabled
        # GUI target (future sprint): Setup → Cell Zones → Porous Zone → Thermal tab
        if spec.solid_phase_temperature_enabled:
            fields.append(POROUS_SOLID_T_FIELD)
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if not spec.compressible:
            errors.append("fluid (compressible) requires compressible flow type to be enabled.")
        if not spec.energy_on:
            errors.append("fluid (compressible) requires the energy equation to be enabled.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        objs = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region),
            ThermophysicalTransport(region)
        ]
        if reference_pressure_required():
            from foamflow.openfoam.constant.p_ref import PRef
            objs.append(PRef(region))
        if spec.buoyant_pressure_mode in ('p_rgh', 'ph_rgh'):
            from foamflow.openfoam.constant.h_ref import HRef
            objs.append(HRef(region))
        objs.extend(radiation_writer_objects(spec, region))
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        from foamflow.openfoam.v13.adapters.base import gravity_enabled
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            T(reg_prop, time, processor_no),
            Alphat(reg_prop, time, processor_no),
            PointDisplacement(reg_prop, time, processor_no)
        ]
        if gravity_enabled():
            fields.insert(2, P(reg_prop, time, processor_no, "p_rgh"))
        
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        fields.extend(get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no))
        # Porous non-LTE: solid matrix temperature field T.solid
        if spec.solid_phase_temperature_enabled:
            fields.append(PhaseQualifiedField(
                reg_prop, time, processor_no,
                base_name='T',
                phase_name=POROUS_SOLID_PHASE_NAME,
                dimensions='[0 0 0 1 0 0 0]',
                initial_value=300.0,
            ))
        from foamflow.openfoam.v13.adapters.cross_physics import (
            radiation_field_objects, user_scalar_field_objects, species_field_objects
        )
        fields.extend(radiation_field_objects(spec, region, time, processor_no))
        fields.extend(user_scalar_field_objects(spec, region, time, processor_no))
        fields.extend(species_field_objects(spec, region, time, processor_no))
        return fields
