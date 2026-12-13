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
from foamflow.coredb.coredb_reader import CoreDBReader

class SinglePhaseEnergyAdapter(SolverFamilyAdapter):
    @property
    def family_key(self) -> str:
        return "single_phase_with_energy"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        files = ["physicalProperties", "momentumTransport", "thermophysicalTransport"]
        if reference_pressure_required():
            # Buoyant (p_rgh) formulation reads the reference pressure
            # from constant/pRef (G-05), mirroring FluidAdapter.
            files.append("pRef")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh, writes_href  # T8-S2 D7: the one p/p_rgh rule
        # p_rgh only for gravity-driven (buoyant) cases (see FluidAdapter note).
        fields = ["U", "p", "T"]
        if solves_p_rgh(spec=spec, module='fluid'):  # WB-142
            fields.insert(2, "p_rgh")
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.compressible:
            errors.append("single_phase_with_energy requires incompressible flow type.")
        if not spec.energy_on:
            errors.append("single_phase_with_energy requires the energy equation to be enabled.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.openfoam.v13.adapters.cross_physics import radiation_writer_objects
        from foamflow.openfoam.v13.adapters.base import reference_pressure_required
        objs = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region),
            *([ThermophysicalTransport(region)] if _transport_file_written(region) else [])  # RX1-010
        ]
        if reference_pressure_required():
            from foamflow.openfoam.constant.p_ref import PRef
            objs.append(PRef(region))
        objs.extend(radiation_writer_objects(spec, region))
        return objs

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh, writes_href  # T8-S2 D7: the one p/p_rgh rule
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            T(reg_prop, time, processor_no),
            # FF-0884: alphat only through get_adapter_turbulence_field_objects (it was written twice)
            PointDisplacement(reg_prop, time, processor_no)
        ]
        if solves_p_rgh(spec=spec, module='fluid'):  # WB-142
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
        return fields


# FA-RG2-9: a p_rgh / ph_rgh case writes constant/hRef, as the fluid adapter does
# (OpenFOAM 13 buoyancy.C:48-58 reads hRef READ_IF_PRESENT).
_writer_objects_before_href = SinglePhaseEnergyAdapter.writer_objects


def _writer_objects_with_href(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
    objs = _writer_objects_before_href(self, spec, region)
    if __import__('foamflow.openfoam.v13.pressure_formulation', fromlist=['writes_href']).writes_href(spec=spec, module='fluid'):  # T8-S2 D7
        from foamflow.openfoam.constant.h_ref import HRef
        objs.append(HRef(region))
    return objs


_writer_objects_with_href.__wrapped__ = _writer_objects_before_href
SinglePhaseEnergyAdapter.writer_objects = _writer_objects_with_href

# RX1-010 (T8-S9): whether constant/thermophysicalTransport is written is one
# decision for every adapter (a mixture region only in explicit mode).
from foamflow.openfoam.validation.species_transport_rules import file_written as _transport_file_written  # noqa: E402,F401


# ---- FF-0890 (MRMP lane Z): the manifest lists what the writers emit -------------------------------------------
# writer_objects() writes constant/hRef when writes_href holds, and field_objects() writes 0/ph_rgh when hydrostaticPressureRequired holds; the manifest now lists the same
# names under the same predicates, so the manifest check (base.py) and the field list see them. hRef is read
# READ_IF_PRESENT (buoyancy.C:48-58) and ph_rgh by hydrostaticInitialisation (hydrostaticInitialisation.C:51-66).
_required_constant_files_before_ff0890 = SinglePhaseEnergyAdapter.required_constant_files


def _required_constant_files_ff0890(self, spec):
    files = list(_required_constant_files_before_ff0890(self, spec))
    from foamflow.openfoam.v13.pressure_formulation import writes_href
    if 'hRef' not in files and writes_href(spec=spec, module='fluid'):
        files.append('hRef')
    return files


_required_constant_files_ff0890.__wrapped__ = _required_constant_files_before_ff0890
SinglePhaseEnergyAdapter.required_constant_files = _required_constant_files_ff0890


_required_initial_fields_before_ff0890 = SinglePhaseEnergyAdapter.required_initial_fields


def _required_initial_fields_ff0890(self, spec, region):
    fields = list(_required_initial_fields_before_ff0890(self, spec, region))
    from foamflow.openfoam.v13.hydrostatic_pressure import hydrostaticPressureRequired
    if 'ph_rgh' not in fields and hydrostaticPressureRequired(None, region):
        fields.insert(fields.index('p_rgh') + 1 if 'p_rgh' in fields else len(fields), 'ph_rgh')
    return fields


_required_initial_fields_ff0890.__wrapped__ = _required_initial_fields_before_ff0890
SinglePhaseEnergyAdapter.required_initial_fields = _required_initial_fields_ff0890
