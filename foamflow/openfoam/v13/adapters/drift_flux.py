# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.phase_properties_drift_flux import PhasePropertiesDriftFlux
from foamflow.openfoam.constant.phase_physical_properties import PhasePhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.boundary_conditions.alpha import Alpha

class DriftFluxAdapter(SolverFamilyAdapter):
    """Adapter for incompressibleDriftFlux cases."""

    @property
    def family_key(self) -> str:
        return "drift_flux"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        files = ["phaseProperties", "momentumTransport"]
        # physicalProperties.<phase> for each phase
        for region in spec.regions:
            primary = RegionDB.getMaterial(region)
            secondaries = RegionDB.getSecondaryMaterials(region)
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                files.append(f"physicalProperties.{name}")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p", "p_rgh"]
        # Add alpha fields
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        for mid in [primary] + secondaries:
            name = MaterialDB.getOpenfoamName(mid)
            fields.append(f"alpha.{name}")

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "physicalProperties", "thermophysicalTransport"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.compressible:
            errors.append("incompressibleDriftFlux does not support compressible flow type.")

        for region in spec.regions:
            from foamflow.coredb.coredb import CoreDB
            from foamflow.coredb.region_db import RegionDB
            db = CoreDB()
            base = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/driftFlux'
            if db.exists(base + '/mixtureViscosityModel'):
                visc_model = db.getValue(base + '/mixtureViscosityModel')
                if visc_model not in ('BinghamPlastic', 'HerschelBulkley', 'Quemada', 'plastic', 'slurry'):
                    errors.append(f"Unsupported drift-flux mixture viscosity model '{visc_model}'. Valid models are BinghamPlastic, HerschelBulkley, Quemada, plastic, slurry.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        writers = [
            PhasePropertiesDriftFlux(region),
            TurbulenceProperties(region)
        ]
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        for mid in [primary] + secondaries:
            name = MaterialDB.getOpenfoamName(mid)
            writers.append(PhasePhysicalProperties(region, name, mid))
        return writers

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            P(reg_prop, time, processor_no, "p_rgh"),
            PointDisplacement(reg_prop, time, processor_no)
        ]

        # Add alpha fields
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        for mid in [primary] + secondaries:
            fields.append(Alpha(reg_prop, time, processor_no, mid))
        
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        fields.extend(get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no))
        return fields
