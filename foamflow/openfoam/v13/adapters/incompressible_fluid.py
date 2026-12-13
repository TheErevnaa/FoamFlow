# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.coredb.coredb_reader import CoreDBReader

class IncompressibleFluidAdapter(SolverFamilyAdapter):
    @property
    def family_key(self) -> str:
        return "incompressible_single_phase"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        return ["physicalProperties", "momentumTransport"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p"]
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        from foamflow.openfoam.v13.point_motion_fields import point_motion_field_names
        fields.extend(point_motion_field_names(spec, region))
        fields.extend(self._wave_alpha_names(region))  # GG-801
        return fields

    @staticmethod
    def _wave_alpha_names(region) -> List[str]:
        from foamflow.openfoam.boundary_conditions.wave_alpha import WaveAlpha
        # A query for a region the case does not have (the expression dialogs
        # ask with region '' before any region exists) must not abort the whole
        # required-field list: U and p are still active (R2 T1).
        try:
            props = CoreDBReader().getRegionProperties(region)
        except LookupError:
            return []
        return ['alpha'] if WaveAlpha.needed(props) else []

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.compressible:
            errors.append("incompressibleFluid only supports incompressible flow. Change flow type to incompressible.")
        if spec.energy_on:
            errors.append("incompressibleFluid does not support energy equations. Turn energy model off.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects, external_data_writer_objects
        objs = [
            PhysicalProperties(region, energy_on=False),
            TurbulenceProperties(region)
        ]
        objs.extend(radiation_writer_objects(spec, region) + external_data_writer_objects(region))  # LWB-087
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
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

        # Dynamic mesh: the point-motion field the configured motion solver reads
        if __import__('foamflow.openfoam.v13.point_motion_fields', fromlist=['x']).region_dynamic_mesh_enabled(spec, region):  # T8-S2 D11
            from foamflow.openfoam.v13.point_motion_fields import point_motion_field_objects
            fields.extend(point_motion_field_objects(spec, region, reg_prop, time, processor_no))

        from foamflow.openfoam.boundary_conditions.wave_alpha import WaveAlpha
        if WaveAlpha.needed(reg_prop):  # GG-801: setWaves-filled 0/alpha of a wave case
            fields.append(WaveAlpha(reg_prop, time, processor_no))

        return fields + __import__('foamflow.openfoam.v13.single_phase_stress', fromlist=['x']).stress_field_objects(region, reg_prop, time, processor_no)  # LWB-088

    def pressure_dimensions(self, spec: CaseSpec, field: str) -> str:
        if field == 'p':
            return '[0 2 -2 0 0 0 0]'
        return '[1 -1 -2 0 0 0 0]'

    def required_keywords(self, spec: CaseSpec) -> dict:
        return {
            "constant/physicalProperties": ["viscosityModel"],
            "system/fvSolution": ["SIMPLE" if spec.time_mode == "steady" else "PIMPLE"]
        }
