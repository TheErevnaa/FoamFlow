# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.rho import Rho
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.coredb.coredb_reader import CoreDBReader

class ShockFluidAdapter(SolverFamilyAdapter):
    @property
    def family_key(self) -> str:
        return "density_based_compressible"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        return ["physicalProperties", "momentumTransport"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p", "T", "rho", "alphat"]
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        if spec.dynamic_mesh_enabled:
            fields.append("pointMotionU")
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.time_mode != "transient":
            errors.append("shockFluid requires transient time stepping. Enable time transient mode.")
        if not spec.energy_on:
            errors.append("shockFluid requires the energy equation to be enabled.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects
        objs = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region)
        ]
        objs.extend(radiation_writer_objects(spec, region))
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            T(reg_prop, time, processor_no),
            Rho(reg_prop, time, processor_no),
            Alphat(reg_prop, time, processor_no),
            PointDisplacement(reg_prop, time, processor_no)
        ]
        
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        fields.extend(get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no))
        from foamflow.openfoam.v13.adapters.cross_physics import (
            radiation_field_objects, user_scalar_field_objects, species_field_objects
        )
        fields.extend(radiation_field_objects(spec, region, time, processor_no))
        fields.extend(user_scalar_field_objects(spec, region, time, processor_no))
        fields.extend(species_field_objects(spec, region, time, processor_no))

        # Dynamic mesh: pointMotionU (pointVectorField)
        if spec.dynamic_mesh_enabled:
            from foamflow.openfoam.boundary_conditions.point_motion import PointMotionU
            fields.append(PointMotionU(reg_prop, time, processor_no))

        return fields
