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
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.coredb.coredb_reader import CoreDBReader

class ShockFluidAdapter(SolverFamilyAdapter):
    @property
    def family_key(self) -> str:
        return "density_based_compressible"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        # FF-0883: a viscous shockFluid reads constant/thermophysicalTransport
        # (shockFluid.C:148-177); the manifest check skips it where the file rule says no file.
        return ["physicalProperties", "momentumTransport"] + ([] if _inviscid() else ["thermophysicalTransport"])

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        # FA-A27-2: no 0/rho. shockFluid reads rho READ_IF_PRESENT and then sets
        # p = rho/psi (shockFluid.C:105-117, pressureCorrector.C:33), so a constant
        # rho recomputes the initial p; the tutorials (forwardStep/0) carry T U p only.
        fields = ["U", "p", "T"]   # FA-A27-6: alphat only through turbulence
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        from foamflow.openfoam.v13.point_motion_fields import point_motion_field_names
        fields.extend(point_motion_field_names(spec, region))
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
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects, external_data_writer_objects
        objs = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region),
            *([ThermophysicalTransport(region)] if _writes_thermophysical_transport(region) else [])  # FF-0883
        ]
        objs.extend(radiation_writer_objects(spec, region) + external_data_writer_objects(region))  # LWB-087
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            T(reg_prop, time, processor_no),
            # FF-0884: alphat only through get_adapter_turbulence_field_objects (it was written twice)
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

        return fields

    def total_pressure_bc_fields(self, spec: CaseSpec, region: str) -> dict:
        """FA-A74-5: the high-speed form of totalPressure on shockFluid.

        dynamicPressureFvPatchScalarField.C:120-122 defaults psi to none and gamma
        to 1, which selects the low-speed p0 - 0.5 rho |U|^2 form (:55-60); with psi
        and gamma > 1 it applies the isentropic form (:62-80). The tutorial writes
        rho none; psi psi; gamma 1.4 (tutorials/shockFluid/LadenburgJet60psi/0.orig/p:40-47).
        gamma = Cp / (Cp - R/W) of the region gas at its initial temperature.
        """
        from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.initialization_db import InitializationDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        db = CoreDBReader()
        mid = RegionDB.getMaterial(region)
        ivx = InitializationDB.getXPath(region) + '/initialValues'
        t = float(db.getValue(ivx + '/temperature'))
        materials = MaterialDB.getMaterialComposition(ivx + '/species', mid)
        cp = db.getSpecificHeat(materials, t)
        mw = db.getMolecularWeight(materials)
        return {
            'rho': 'none',
            'psi': 'psi',
            'gamma': cp / (cp - UNIVERSAL_GAS_CONSTANT / mw),
        }


def _inviscid() -> bool:
    """FF-0883: an inviscid shockFluid (max(mu) == 0) builds no thermophysical
    transport model (shockFluid.C:148-177), so it reads no constant/thermophysicalTransport."""
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
    return TurbulenceModelsDB.getModel() == TurbulenceModel.INVISCID


def _writes_thermophysical_transport(region) -> bool:
    """FF-0883: gated like FluidAdapter (the RX1-010 file rule) and not inviscid.

    Without the file v13 selects unityLewisEddyDiffusivity with Prt = 1
    (RASThermophysicalTransportModel.C:116-137, unityLewisEddyDiffusivity.C:88-92),
    which silently replaced the stored Energy Prandtl Number."""
    return not _inviscid() and _transport_file_written(region)


from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport  # noqa: E402
from foamflow.openfoam.validation.species_transport_rules import file_written as _transport_file_written  # noqa: E402,F401
