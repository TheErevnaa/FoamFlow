# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.physical_properties import PhysicalProperties
from foamflow.openfoam.constant.turbulence_properties import TurbulenceProperties

from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.coredb.coredb_reader import CoreDBReader

class DenseParticleFluidAdapter(SolverFamilyAdapter):
    """Adapter for incompressibleDenseParticleFluid (dense DPM colliding/MPPIC) cases."""

    def __init__(self, family_key: str):
        self._family_key = family_key

    @property
    def family_key(self) -> str:
        return self._family_key

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
        cname = "air"
        if props.enabled and props.clouds:
            cname = props.clouds[0].carrier_phase
        return ["physicalProperties", f"momentumTransport.{cname}"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
        cname = "air"
        if props.enabled and props.clouds:
            cname = props.clouds[0].carrier_phase

        # No "alphac": v13 incompressibleDenseParticleFluid reads the carrier
        # fraction as alpha.<continuousPhase> (READ_IF_PRESENT) and no v13 code
        # reads an object named "alphac" (that word is only DenseDragForce's
        # coefficient keyword, whose value is alpha.<continuousPhase>).
        # FA-RE-018: no rho.<phase>; v13 builds it NO_READ from the viscosity
        # dict (incompressibleDenseParticleFluid.C:145-160).
        fields = [f"U.{cname}", "p"]  # WB-047/051: no 0/mu
        if _writes_carrier_alpha(props):  # LWB-132
            fields.append(f"alpha.{cname}")
        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        for tf in get_adapter_turbulence_fields(spec, region):
            fields.append(f"{tf}.{cname}")
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties", "thermophysicalTransport", "speciesThermo"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if spec.compressible:
            errors.append("Dense DPM requires incompressible flow.")
        if spec.energy_on:
            errors.append("Dense DPM does not support energy/temperature equations.")
        if spec.multiphase_model != "off":
            errors.append("Dense DPM does not support multiphase models.")
        if not spec.fluid_regions:
            errors.append("Dense DPM requires at least one fluid carrier region.")

        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()

        collision = (props.dense.collisionModel or "").lower()
        if collision == "dem":
            for value, label in (
                (props.dense.youngModulus, "Young's modulus"),
                (props.dense.poissonsRatio, "Poisson's ratio"),
                (props.dense.frictionCoeff, "friction coefficient"),
            ):
                try:
                    if float(value.text) < 0:
                        errors.append(f"Dense DEM {label} must be non-negative.")
                except Exception:
                    errors.append(f"Dense DEM {label} must be numeric.")
        elif collision == "mppic":
            if not props.dense.packingModel:
                errors.append("Dense MPPIC requires a packing model.")
            if not props.dense.dampingModel:
                errors.append("Dense MPPIC requires a damping model.")
            if not props.dense.isotropyModel:
                errors.append("Dense MPPIC requires an isotropy model.")
        else:
            errors.append(f'Unsupported dense DPM collision model "{props.dense.collisionModel}".')
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
        cname = "air"
        if props.enabled and props.clouds:
            cname = props.clouds[0].carrier_phase
        writers = [
            PhysicalProperties(region, energy_on=False),
            TurbulenceProperties(region, name=f"momentumTransport.{cname}"),
        ]
        return writers

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        
        from foamflow.openfoam.boundary_conditions.pointDisplacement import PointDisplacement
        from foamflow.openfoam.boundary_conditions.generic_field import PhaseQualifiedField
        
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
        cname = "air"
        if props.enabled and props.clouds:
            cname = props.clouds[0].carrier_phase

        def phase_field(cls_type, *args, **kwargs):
            field_obj = cls_type(reg_prop, time, processor_no, *args, **kwargs)
            field_obj._header['object'] = f"{field_obj._header['object']}.{cname}"
            return field_obj

        fields = [
            phase_field(U),
            P(reg_prop, time, processor_no, "p"),
            PointDisplacement(reg_prop, time, processor_no)
        ]
        if _writes_carrier_alpha(props):  # LWB-132
            fields.append(PhaseQualifiedField(
                reg_prop, time, processor_no,
                base_name='alpha',
                phase_name=cname,
                dimensions='[0 0 0 0 0 0 0]',
                initial_value=1.0,
            ))

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_field_objects
        for tf_obj in get_adapter_turbulence_field_objects(spec, reg_prop, time, processor_no):
            tf_obj._header['object'] = f"{tf_obj._header['object']}.{cname}"
            fields.append(tf_obj)
        # WB-047/051: no 0/mu. v13 incompressibleDenseParticleFluid.C:163-171 builds
        # mu.<carrier> as rhoc*viscosity->nu() (NO_READ); no tutorial ships 0/mu.
        return fields

    def pressure_dimensions(self, spec: CaseSpec, field: str) -> str:
        if field == 'p':
            return '[0 2 -2 0 0 0 0]'
        return '[1 -1 -2 0 0 0 0]'

    def total_pressure_bc_fields(self, spec: CaseSpec, region: str) -> dict:
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
        cname = "air"
        if props.enabled and props.clouds:
            cname = props.clouds[0].carrier_phase
        return {
            'U': f'U.{cname}',
            'phi': f'phi.{cname}'
        }

    def required_keywords(self, spec: CaseSpec) -> dict:
        return {
            "constant/physicalProperties": ["continuousPhaseName"],
            "system/fvSolution": ["PIMPLE"]
        }


def _writes_carrier_alpha(props) -> bool:
    """LWB-132 (t027 cyclone, t028 Goldschmidt): never write 0/alpha.<carrier>.

    v13 incompressibleDenseParticleFluid.C:174-186 constructs alphac_ READ_IF_PRESENT
    and overwrites it every step with max(1 - clouds.alpha(), alphacMin)
    (:228, :291); the v13 MPPIC tutorials ship no alpha.<carrier>. The file this
    adapter wrote carried an inlet fixedValue 1, which pins the carrier fraction
    at the patch the parcels are injected through. With no file v13 builds the
    field with calculated patches from the cloud, as the tutorials run.
    """
    return False
