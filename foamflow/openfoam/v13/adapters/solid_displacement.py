# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.solid_physical_properties import SolidPhysicalProperties
from foamflow.openfoam.boundary_conditions.d_displacement import DDisplacement
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.coredb.coredb_reader import CoreDBReader

class SolidDisplacementAdapter(SolverFamilyAdapter):
    """Adapter for solidDisplacement cases (structural mechanics)."""

    @property
    def family_key(self) -> str:
        return "solid_displacement"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        return ["physicalProperties"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["D", "T"]
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "mechanicalProperties", "thermalProperties", "momentumTransport"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if not spec.solid_regions:
            errors.append("Solid displacement solver requires at least one solid region.")
        for rname in spec.regions:
            role = spec.region_roles.get(rname)
            if role != 'solid':
                errors.append(f'solidDisplacement region "{rname}" must use a solid material.')

        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        return [SolidPhysicalProperties(region)]

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        fields = [
            DDisplacement(reg_prop, time, processor_no),
            T(reg_prop, time, processor_no)
        ]
        return fields
