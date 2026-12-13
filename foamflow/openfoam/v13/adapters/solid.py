# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.solid_physical_properties import SolidPhysicalProperties
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

class SolidAdapter(SolverFamilyAdapter):
    """Adapter for solid regions in multi-region configurations."""

    @property
    def family_key(self) -> str:
        return "solid"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        return ["physicalProperties"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        return ["T"]

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "mechanicalProperties", "thermalProperties", "momentumTransport"]

    def validate(self, spec: CaseSpec) -> List[str]:
        return []

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects
        objs = [SolidPhysicalProperties(region)]
        # MOD-013: writes nothing unless the region stores a solidTransport
        # choice (v13 then keeps its isotropic default).
        from foamflow.openfoam.constant.solid_thermophysical_transport import SolidThermophysicalTransport
        objs.append(SolidThermophysicalTransport(region))
        # A solid region in a CHT case with radiation on authors its own
        # radiationProperties (opaqueSolid — see RadiationProperties.build) so it
        # is GUI-authored, not left as a mesh-prep tutorial leftover.
        objs.extend(radiation_writer_objects(spec, region))
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        fields = [T(reg_prop, time, processor_no)]
        if DynamicMeshService().hasMotionForRegion(region):
            fields.append(PointDisplacement(reg_prop, time, processor_no))
        return fields
