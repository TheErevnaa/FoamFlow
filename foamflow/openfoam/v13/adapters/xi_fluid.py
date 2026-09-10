# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties
from foamflow.openfoam.constant.combustion_properties_xi import CombustionPropertiesXi
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.b import B
from foamflow.openfoam.boundary_conditions.xi import Xi
from foamflow.coredb.coredb_reader import CoreDBReader

class XiFluidAdapter(SolverFamilyAdapter):
    """Adapter for premixed combustion (XiFluid) cases."""

    @property
    def family_key(self) -> str:
        return "premixed_combustion"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        # No "thermophysicalTransport": XiFluid holds its transport model as a
        # CONCRETE unityLewisEddyDiffusivity member (XiFluid.H) and calls no ::New,
        # so the dictionary's RAS/model keyword is never looked up (FF-0079).
        return ["physicalProperties", "momentumTransport", "combustionProperties"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution", "fvOptions"]

    @staticmethod
    def _needsSuField() -> bool:
        """True when an initial 0/Su field must be written.

        Su (laminar flame speed) is a solver field only when (a) computed from a
        correlation (Gulder, ...) rather than held constant — a constant Su is
        just a number, no field (1D ships no 0/Su) — AND (b) the flame wrinkling
        uses the TRANSPORT Xi model, whose Xi transport equation references the
        Su field so it must exist and be non-zero, AND (c) a mover is active.
        The transport-Xi + moving-mesh combination (kivaTest) initialises Su=0 on
        newly created cells → the XiEq divides by Su → needs it pre-seeded. The
        EQUILIBRIUM Xi model (engine2Valve2D) computes Xi=XiEq directly and lets
        the solver auto-create Su, so it ships no 0/Su even with a mover. Static
        transport cases (stratified/moriyoshi) also ship none."""
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        try:
            params = SpeciesCombustionModelDB.getPremixedXiParams()
            computed = (params.get('suModel') or 'constant') != 'constant'
            transport = (params.get('xiModel') or '') == 'transport'
        except Exception:
            return False
        if not (computed and transport):
            return False
        try:
            from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
            from foamflow.base.dynamic_mesh.dynamic_mesh import resolveMoverType, MoverType
            return resolveMoverType(DynamicMeshService().getDynamicMesh()) != MoverType.NONE
        except Exception:
            return False

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p", "T", "alphat", "b", "Xi", "Tu"]
        # ft/fu for every inhomogeneous variant.
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'leanInhomogeneous', 'inhomogeneousEGR'):
            fields.extend(['ft', 'fu'])
        # egr only for inhomogeneous / inhomogeneousEGR — NOT leanInhomogeneous
        # (verified: the stratified inhomogeneous tutorial ships 0/egr; the
        # kivaTest leanInhomogeneous tutorial does not).
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'inhomogeneousEGR'):
            fields.append('egr')
        if self._needsSuField():
            fields.append('Su')
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if not spec.compressible:
            errors.append("XiFluid premixed combustion requires compressible flow.")
        if not spec.energy_on:
            errors.append("XiFluid premixed combustion requires the energy equation.")
        if spec.combustion_model != "premixed":
            errors.append("XiFluid requires the premixed combustion model.")

        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        xi_params = SpeciesCombustionModelDB.getPremixedXiParams()
        fuel = (xi_params.get('fuel') or '').strip()
        if not fuel:
            errors.append("Premixed combustion requires a fuel name.")
        try:
            if xi_params.get('equivalenceRatio', 0) <= 0:
                errors.append("Premixed combustion equivalence ratio must be greater than zero.")
        except Exception:
            errors.append("Premixed combustion equivalence ratio must be numeric.")

        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        writers = [
            PhysicalProperties(region, energy_on=True),
            TurbulenceProperties(region),
            # ThermophysicalTransport is deliberately NOT written for XiFluid:
            # the solver never runs the RAS selector, so the emitted model keyword
            # would be dead while Prt silently reached a model it was not set for
            # (FF-0079). The model selection is disabled for this workflow.
            CombustionPropertiesXi(region)
        ]

        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.constant.raw_data_file import RawDataFile
        for role, info in SpeciesCombustionModelDB.getExternalDataFiles().items():
            writers.append(RawDataFile(info['src'], info['target'], region))

        return writers

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
        
        from foamflow.openfoam.boundary_conditions.tu import Tu
        fields = [
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p"),
            T(reg_prop, time, processor_no),
            Alphat(reg_prop, time, processor_no),
            B(reg_prop, time, processor_no),
            Xi(reg_prop, time, processor_no),
            Tu(reg_prop, time, processor_no),
            PointDisplacement(reg_prop, time, processor_no)
        ]

        # ft/fu for every inhomogeneous variant; egr only for inhomogeneous /
        # inhomogeneousEGR (leanInhomogeneous, e.g. kivaTest, has no egr field).
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'leanInhomogeneous', 'inhomogeneousEGR'):
            from foamflow.openfoam.boundary_conditions.combustion_fields import Ft, Fu
            fields.append(Ft(reg_prop, time, processor_no))
            fields.append(Fu(reg_prop, time, processor_no))
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'inhomogeneousEGR'):
            from foamflow.openfoam.boundary_conditions.combustion_fields import Egr
            fields.append(Egr(reg_prop, time, processor_no))

        # Laminar flame speed field Su — only when computed AND a mover is active
        # (see _needsSuField): a moving mesh initialises Su=0 on new cells and the
        # transport flame-wrinkling XiEq divides by Su, so it must be pre-seeded.
        if self._needsSuField():
            from foamflow.openfoam.boundary_conditions.su import Su
            fields.append(Su(reg_prop, time, processor_no))

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        fields.extend(get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no))
        return fields
