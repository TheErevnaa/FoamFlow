# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.phase_properties import PhaseProperties
from foamflow.openfoam.constant.phase_physical_properties import PhasePhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.boundary_conditions.alpha import Alpha
from foamflow.openfoam.boundary_conditions.generic_field import PhaseQualifiedField

class VOFAdapter(SolverFamilyAdapter):
    """Adapter for Volume of Fluid (VoF) cases (incompressible and compressible)."""

    def __init__(self, family_key: str):
        self._family_key = family_key

    @property
    def family_key(self) -> str:
        return self._family_key

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        from foamflow.coredb.stress_model_db import StressModelDB
        files = ["phaseProperties", "momentumTransport"]
        # In v13, each phase has a physicalProperties.<phase> file
        db = CoreDBReader()
        for region in spec.regions:
            primary = RegionDB.getMaterial(region)
            secondaries = RegionDB.getSecondaryMaterials(region)
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                files.append(f"physicalProperties.{name}")
            # twoPhaseTransport: each phase also has momentumTransport.<phase>
            if StressModelDB.isPerPhaseMomentumTransport(region):
                for mid in [primary] + secondaries:
                    name = MaterialDB.getOpenfoamName(mid)
                    files.append(f"momentumTransport.{name}")

        if spec.compressible:
            files.append("thermophysicalTransport")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p", "p_rgh"]
        # Add alpha fields
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        mids = secondaries
        if len(secondaries) > 1:
            mids = [primary] + secondaries
        for mid in mids:
            name = MaterialDB.getOpenfoamName(mid)
            fields.append(f"alpha.{name}")

        if spec.compressible:
            # CompressibleVoF: each phase has its own thermophysical model.
            # Keep canonical required fields phase-qualified; field_objects()
            # also emits shared T as Foundation v13 runtime compatibility.
            # Evidence: tutorials/compressibleVoF/angledDuct/0/T.air + /0/T.water
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(f"T.{name}")
                fields.append(f"alphat.{name}")

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))

        # sigma.<phase> for VOF surface tension cases
        if spec.vof_surface_tension_model not in ('none', 'off', ''):
            for mid in mids:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(f"sigma.{name}")

        # sigma.<phase> (viscoelastic extra-stress) for Maxwell/Giesekus phases.
        from foamflow.coredb.stress_model_db import StressModelDB
        for mid in [primary] + secondaries:
            if StressModelDB.needsStressField(mid):
                name = MaterialDB.getOpenfoamName(mid)
                fld = f"sigma.{name}"
                if fld not in fields:
                    fields.append(fld)

        # tracer.<phase> for VOF tracer workflow
        if spec.vof_tracer_enabled:
            for mid in mids:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(f"tracer.{name}")

        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "physicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.compressible and "compressible" not in self._family_key:
            errors.append("VoF family mismatch: case is compressible but family is incompressible.")
        if not spec.compressible and "compressible" in self._family_key:
            errors.append("VoF family mismatch: case is incompressible but family is compressible.")
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.coredb.stress_model_db import StressModelDB
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)

        if StressModelDB.isPerPhaseMomentumTransport(region):
            # twoPhaseTransport: mixture momentumTransport + one per phase.
            from foamflow.openfoam.constant.phase_momentum_transport import (
                MixtureMomentumTransport, PhaseMomentumTransport)
            writers = [PhaseProperties(region), MixtureMomentumTransport(region)]
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                writers.append(PhaseMomentumTransport(region, name, mid))
        else:
            writers = [PhaseProperties(region), TurbulenceProperties(region)]

        # Add per-phase physicalProperties
        for mid in [primary] + secondaries:
            name = MaterialDB.getOpenfoamName(mid)
            writers.append(PhasePhysicalProperties(region, name, mid))

        if spec.compressible:
            writers.append(ThermophysicalTransport(region))
            # compressibleVoF thermo needs the ABSOLUTE pressure level. Cases
            # that run gauge p_rgh (internal 0) pin the level through
            # constant/pRef (angledDuct: pRef 1e5, all-gradient/gauge p_rgh
            # boundaries) — without it the liquid h(T,p) inversion runs at
            # p≈0 and aborts with negative T.
            from foamflow.openfoam.v13.adapters.base import reference_pressure_required
            if reference_pressure_required():
                from foamflow.openfoam.constant.p_ref import PRef
                writers.append(PRef(region))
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
        mids = secondaries
        if len(secondaries) > 1:
            mids = [primary] + secondaries
        for mid in mids:
            fields.append(Alpha(reg_prop, time, processor_no, mid))

        # sigma.<phase> viscoelastic extra-stress field for Maxwell/Giesekus phases
        from foamflow.coredb.stress_model_db import StressModelDB
        from foamflow.openfoam.boundary_conditions.sigma import Sigma
        for mid in [primary] + secondaries:
            if StressModelDB.needsStressField(mid):
                fields.append(Sigma(reg_prop, time, processor_no, mid))

        if spec.compressible:
            # CompressibleVoF canonical setup uses per-phase T.<name> and
            # alphat.<name>; Foundation v13 startup also reads shared T.
            fields.append(T(reg_prop, time, processor_no))
            for mid in [primary] + secondaries:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(PhaseQualifiedField(
                    reg_prop, time, processor_no,
                    base_name='T',
                    phase_name=name,
                    dimensions='[0 0 0 1 0 0 0]',
                    initial_value=300.0,
                    # Per-phase T is a solver-derived slave of the mixture energy
                    # in compressibleVoF — `calculated` on every real patch
                    # (angledDuct 0/T.water/T.air), not zeroGradient/fixedValue.
                    all_calculated=True,
                ))
                fields.append(PhaseQualifiedField(
                    reg_prop, time, processor_no,
                    base_name='alphat',
                    phase_name=name,
                    dimensions='[1 -1 -1 0 0 0 0]',
                    initial_value=2.5e-5,
                ))
        
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        fields.extend(get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no))

        # sigma.<phase> for VOF surface tension cases (e.g. climbingRod)
        if spec.vof_surface_tension_model not in ('none', 'off', ''):
            from foamflow.openfoam.boundary_conditions.transport_fields import SigmaPhase
            for mid in mids:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(SigmaPhase(reg_prop, time, processor_no, name))

        # tracer.<phase> for VOF tracer workflow (e.g. damBreakTracer)
        if spec.vof_tracer_enabled:
            for mid in mids:
                name = MaterialDB.getOpenfoamName(mid)
                fields.append(PhaseQualifiedField(
                    reg_prop, time, processor_no,
                    base_name='tracer', phase_name=name,
                    dimensions='[0 0 0 0 0 0 0]'
                ))

        return fields

    def required_keywords(self, spec: CaseSpec) -> dict:
        return {
            "constant/phaseProperties": ["phases"],
            "system/fvSolution": ["PIMPLE"]
        }
