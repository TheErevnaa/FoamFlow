# -*- coding: utf-8 -*-
from typing import List, Optional, Any; from foamflow.openfoam.generation_report import writer_fault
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
        return ["physicalProperties", "momentumTransport", "combustionProperties"] + (["pRef"] if _writes_pref(spec) else [])  # FF-0709

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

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
        except Exception as exc:
            writer_fault('xi_fluid._needsSuField', exc); return False
        if not (computed and transport):
            return False
        try:
            from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
            from foamflow.base.dynamic_mesh.dynamic_mesh import resolveMoverType, MoverType
            return resolveMoverType(DynamicMeshService().getDynamicMesh()) != MoverType.NONE
        except Exception as exc:
            writer_fault('xi_fluid._needsSuField', exc); return False

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p", "T", "b", "Xi", "Tu"]
        from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh, writes_href  # T8-S2 D7: the one p/p_rgh rule
        if solves_p_rgh(spec=spec, module='XiFluid'):   # FA-RP1-10, as isothermal_fluid.py
            fields.insert(2, "p_rgh")
        # ft/fu for every inhomogeneous variant.
        # FA-A27-9: v13 specieNames: inhomogeneous {ft, fu, b}, leanInhomogeneous {ft, b},
        # inhomogeneousEGR {ft, fu, b, egr} (inhomogeneousMixture.H:124-126,
        # leanInhomogeneousMixture.H:124-126, inhomogeneousEGRMixture.H:125-127).
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'leanInhomogeneous', 'inhomogeneousEGR'):
            fields.append('ft')
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'inhomogeneousEGR'):
            fields.append('fu')
        if spec.premixed_xi_mixture_type == 'inhomogeneousEGR':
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
        from foamflow.openfoam.constant.raw_data_file import RawDataFile, external_data_files_as_written
        for role, info in external_data_files_as_written().items():  # LWB-029
            writers.append(RawDataFile(info['src'], info['target'], region))

        # FF-0709: XiFluid is an isothermalFluid (XiFluid.H:143), so with 0/p_rgh it builds
        # buoyancy, which reads constant/hRef and constant/pRef (buoyancy.C:48-72), as
        # isothermal_fluid.py and fluid.py write them.
        from foamflow.openfoam.v13.pressure_formulation import writes_href
        if writes_href(spec=spec, module='XiFluid'):
            from foamflow.openfoam.constant.h_ref import HRef
            writers.append(HRef(region))
        if _writes_pref(spec):
            from foamflow.openfoam.constant.p_ref import PRef
            writers.append(PRef(region))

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
            # FF-0884: alphat only through get_adapter_turbulence_field_objects (it was written twice)
            B(reg_prop, time, processor_no),
            Xi(reg_prop, time, processor_no),
            Tu(reg_prop, time, processor_no),
            PointDisplacement(reg_prop, time, processor_no)
        ]

        from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh, writes_href  # T8-S2 D7: the one p/p_rgh rule
        if solves_p_rgh(spec=spec, module='XiFluid'):   # FA-RP1-10
            fields.insert(2, P(reg_prop, time, processor_no, "p_rgh"))

        # ft/fu for every inhomogeneous variant; egr only for inhomogeneous /
        # inhomogeneousEGR (leanInhomogeneous, e.g. kivaTest, has no egr field).
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'leanInhomogeneous', 'inhomogeneousEGR'):
            from foamflow.openfoam.boundary_conditions.combustion_fields import Ft, Fu
            fields.append(Ft(reg_prop, time, processor_no))
        if spec.premixed_xi_mixture_type in ('inhomogeneous', 'inhomogeneousEGR'):
            fields.append(Fu(reg_prop, time, processor_no))
        if spec.premixed_xi_mixture_type == 'inhomogeneousEGR':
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


def _writes_pref(spec) -> bool:
    """FF-0709: constant/pRef for a buoyant XiFluid case (as isothermal_fluid._writes_pref).

    With 0/p_rgh present XiFluid (an isothermalFluid, XiFluid.H:143) constructs buoyancy
    (buoyancy.C:99-112), which reads pRef READ_IF_PRESENT with default 0 (buoyancy.C:61-72).
    At construction p_rgh = p - rho*gh - pRef (hydrostaticInitialisation.C:118) and every
    pressure corrector rebuilds p = p_rgh + rho*gh + pRef (correctBuoyantPressure.C:228,245).
    p_rgh is written gauge and 0/p absolute whenever reference_pressure_required() (p.py
    _buoyantPressureIsAbsolute; the prghPressure outlet p is gauge too,
    PrghPressureFvPatchScalarField.C:103-106), so without pRef p fell to about rho*gh, the
    psiThermo density rho = psi*p went to 0 and the run died in a sigFpe in fluidThermo::nu
    (T8-S3 repro A_s141, A_s183). The tutorials pair p_rgh 0 with pRef 1e5
    (tutorials/fluid/hotRoomComfort/constant/pRef, 0/p_rgh).
    """
    from foamflow.openfoam.v13.adapters.base import reference_pressure_required
    from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh
    return solves_p_rgh(spec=spec, module='XiFluid') and reference_pressure_required()


# ---- FF-0890 (MRMP lane Z): the manifest lists what the writers emit -------------------------------------------
# writer_objects() writes constant/hRef when writes_href holds; the manifest now lists the same
# names under the same predicates, so the manifest check (base.py) and the field list see them. hRef is read
# READ_IF_PRESENT (buoyancy.C:48-58) and ph_rgh by hydrostaticInitialisation (hydrostaticInitialisation.C:51-66).
_required_constant_files_before_ff0890 = XiFluidAdapter.required_constant_files


def _required_constant_files_ff0890(self, spec):
    files = list(_required_constant_files_before_ff0890(self, spec))
    from foamflow.openfoam.v13.pressure_formulation import writes_href
    if 'hRef' not in files and writes_href(spec=spec, module='XiFluid'):
        files.append('hRef')
    return files


_required_constant_files_ff0890.__wrapped__ = _required_constant_files_before_ff0890
XiFluidAdapter.required_constant_files = _required_constant_files_ff0890
