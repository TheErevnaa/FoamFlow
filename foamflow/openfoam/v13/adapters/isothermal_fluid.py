# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.rho import Rho
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.coredb.coredb_reader import CoreDBReader

class IsothermalFluidAdapter(SolverFamilyAdapter):
    """Adapter for compressible isothermal single-phase flow (isothermalFluid)."""

    @property
    def family_key(self) -> str:
        return "compressible_isothermal_single_phase"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        return ["physicalProperties", "momentumTransport"] + (["pRef"] if _writes_pref(spec) else [])  # FF-H1333

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh, writes_href  # T8-S2 D7: the one p/p_rgh rule
        fields = ["U", "p", "rho", "T"]
        if solves_p_rgh(spec=spec, module='isothermalFluid'):  # WB-142
            fields.insert(2, "p_rgh")
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        from foamflow.openfoam.v13.point_motion_fields import point_motion_field_names
        fields.extend(point_motion_field_names(spec, region))
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "thermophysicalTransport"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if not spec.compressible:
            errors.append("isothermalFluid requires compressible flow type to be enabled.")
        if spec.energy_on:
            errors.append("isothermalFluid does not support energy equations. Turn energy model off.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects, external_data_writer_objects
        objs = [
            PhysicalProperties(region, energy_on=False),
            TurbulenceProperties(region)
        ]
        if __import__('foamflow.openfoam.v13.pressure_formulation', fromlist=['writes_href']).writes_href(spec=spec, module='isothermalFluid'):  # FA-A28-12, T8-S2 D7
            from foamflow.openfoam.constant.h_ref import HRef
            objs.append(HRef(region))
        if _writes_pref(spec):  # FF-H1333
            from foamflow.openfoam.constant.p_ref import PRef
            objs.append(PRef(region))
        objs.extend(radiation_writer_objects(spec, region) + external_data_writer_objects(region))  # LWB-087
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh, writes_href  # T8-S2 D7: the one p/p_rgh rule
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            Rho(reg_prop, time, processor_no),
            T(reg_prop, time, processor_no),
            PointDisplacement(reg_prop, time, processor_no)
        ]
        if solves_p_rgh(spec=spec, module='isothermalFluid'):  # WB-142
            fields.insert(2, P(reg_prop, time, processor_no, "p_rgh"))
        # FA-A28-13: hydrostaticInitialisation.C:51-66 reads 0/ph_rgh
        # MUST_READ when fvSolution turns hydrostaticInitialisation on; the
        # same predicate (hydrostaticPressureRequired) writes both.
        from foamflow.openfoam.v13.hydrostatic_pressure import hydrostaticPressureRequired
        if hydrostaticPressureRequired(None, region):
            fields.insert(3, P(reg_prop, time, processor_no, "ph_rgh"))
        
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

        return fields + __import__('foamflow.openfoam.v13.single_phase_stress', fromlist=['x']).stress_field_objects(region, reg_prop, time, processor_no)  # LWB-088


def _writes_pref(spec) -> bool:
    """FF-H1333: constant/pRef for a buoyant isothermalFluid case, as fluid.py writes it.

    With 0/p_rgh present isothermalFluid constructs buoyancy (buoyancy.C:99-112), which
    reads pRef READ_IF_PRESENT with default 0 (buoyancy.C:61-72), and every pressure
    corrector rebuilds p = p_rgh + rho*gh + pRef (correctBuoyantPressure.C:228,245).
    p_rgh is written gauge and 0/p absolute whenever reference_pressure_required()
    (p.py _buoyantPressureIsAbsolute), so without pRef the first corrector drops p from
    101325 Pa to about rho*gh, the perfectGas density collapses (correctRho(psi*p - psip0),
    correctBuoyantPressure.C:233) and the run dies in a sigFpe. The tutorials pair
    p_rgh 0 with pRef 1e5 (tutorials/fluid/buoyantCavity/constant/pRef, 0/p_rgh).
    """
    from foamflow.openfoam.v13.adapters.base import reference_pressure_required
    from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh
    return solves_p_rgh(spec=spec, module='isothermalFluid') and reference_pressure_required()


# ---- FF-0890 (MRMP lane Z): the manifest lists what the writers emit -------------------------------------------
# writer_objects() writes constant/hRef when writes_href holds, and field_objects() writes 0/ph_rgh when hydrostaticPressureRequired holds; the manifest now lists the same
# names under the same predicates, so the manifest check (base.py) and the field list see them. hRef is read
# READ_IF_PRESENT (buoyancy.C:48-58) and ph_rgh by hydrostaticInitialisation (hydrostaticInitialisation.C:51-66).
_required_constant_files_before_ff0890 = IsothermalFluidAdapter.required_constant_files


def _required_constant_files_ff0890(self, spec):
    files = list(_required_constant_files_before_ff0890(self, spec))
    from foamflow.openfoam.v13.pressure_formulation import writes_href
    if 'hRef' not in files and writes_href(spec=spec, module='isothermalFluid'):
        files.append('hRef')
    return files


_required_constant_files_ff0890.__wrapped__ = _required_constant_files_before_ff0890
IsothermalFluidAdapter.required_constant_files = _required_constant_files_ff0890


_required_initial_fields_before_ff0890 = IsothermalFluidAdapter.required_initial_fields


def _required_initial_fields_ff0890(self, spec, region):
    fields = list(_required_initial_fields_before_ff0890(self, spec, region))
    from foamflow.openfoam.v13.hydrostatic_pressure import hydrostaticPressureRequired
    if 'ph_rgh' not in fields and hydrostaticPressureRequired(None, region):
        fields.insert(fields.index('p_rgh') + 1 if 'p_rgh' in fields else len(fields), 'ph_rgh')
    return fields


_required_initial_fields_ff0890.__wrapped__ = _required_initial_fields_before_ff0890
IsothermalFluidAdapter.required_initial_fields = _required_initial_fields_ff0890
