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
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["U", "p_rgh"]       # FA-A27-7: incompressibleDriftFlux.C:94-106 builds p NO_READ from p_rgh
        # FA-A27-8: twoPhaseMixture reads alpha.<phase1> only and builds alpha.<phase2> = 1 - alpha1
        # (twoPhaseMixture.C:181-200); phases are written secondaries first (phase_properties_drift_flux.py)
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
        for mid in ([secondaries[0]] if secondaries else [primary]):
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


# ---- FF-0882: constant/hRef (incompressibleDriftFlux.H:75-78 builds buoyancy; buoyancy.C:48-58 reads hRef, default 0) -------------------
_drift_writer_objects_before_ff0882 = DriftFluxAdapter.writer_objects
_drift_required_constant_files_before_ff0882 = DriftFluxAdapter.required_constant_files


def _drift_writer_objects_href(self, spec, region):
    from foamflow.openfoam.v13.adapters import base as _base
    return list(_drift_writer_objects_before_ff0882(self, spec, region)) + _base.multiphase_href_writers(region)


def _drift_required_constant_files_href(self, spec):
    from foamflow.openfoam.v13.adapters import base as _base
    return list(_drift_required_constant_files_before_ff0882(self, spec)) + (
        ['hRef'] if _base.multiphase_href_written() else [])


_drift_writer_objects_href.__wrapped__ = DriftFluxAdapter.writer_objects
_drift_required_constant_files_href.__wrapped__ = DriftFluxAdapter.required_constant_files
DriftFluxAdapter.writer_objects = _drift_writer_objects_href
DriftFluxAdapter.required_constant_files = _drift_required_constant_files_href


# ---- FF-0890: write alpha for the one phase v13 reads (twoPhaseMixture.C:179-200 reads alpha1, builds alpha2) ----
_drift_field_objects_before_ff0890 = DriftFluxAdapter.field_objects


def _drift_read_alpha_mid(region):
    secondaries = RegionDB.getSecondaryMaterials(region)
    return secondaries[0] if secondaries else RegionDB.getMaterial(region)


def _drift_field_objects_one_alpha(self, spec, region, time, processor_no=None):
    keep = _drift_read_alpha_mid(region)
    return [f for f in _drift_field_objects_before_ff0890(self, spec, region, time, processor_no)
            if not (isinstance(f, Alpha) and getattr(f, '_mid', keep) != keep)]


_drift_field_objects_one_alpha.__wrapped__ = DriftFluxAdapter.field_objects
DriftFluxAdapter.field_objects = _drift_field_objects_one_alpha


# ---- FF-0879: refuse a mixture viscosity model whose v13 coefficients are not set ------------------------------
# v13 reads them from optionalSubDict(type()+"Coeffs") (mixtureViscosityModel.H:120-122) with no default.
MIXTURE_VISCOSITY_REQUIRED_COEFFS = {
    'slurry': (),
    'plastic': ('coeff', 'exponent', 'muMax'),                                     # plastic.C:56-73
    'BinghamPlastic': ('coeff', 'exponent', 'muMax',
                       'BinghamCoeff', 'BinghamExponent', 'BinghamOffset'),        # BinghamPlastic.C:56-74 + plastic
    'HerschelBulkley': ('n', 'k', 'tau0'),                                         # HerschelBulkley.C:57-59
    'Quemada': ('muMax',),                                                         # Quemada.C:59-61 (q defaults to 2)
}
_MIXTURE_VISCOSITY_SOURCE = {'plastic': 'plastic.C', 'BinghamPlastic': 'BinghamPlastic.C',
                             'HerschelBulkley': 'HerschelBulkley.C', 'Quemada': 'Quemada.C'}


def missing_mixture_viscosity_coeffs(rname, db=None):
    """(model, [missing keys in v13 order]) for the region's drift-flux mixture viscosity model."""
    from foamflow.coredb.coredb import CoreDB
    db = db if db is not None else CoreDB()
    base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/driftFlux'
    model = db.getValue(base + '/mixtureViscosityModel') if db.exists(base + '/mixtureViscosityModel') else 'slurry'
    if model == 'constant':
        model = 'slurry'
    have = set()
    cxp = base + '/mixtureViscosityCoeffs'
    if db.exists(cxp):
        for child in db.getElement(cxp):
            if (child.text or '').strip():
                have.add(child.tag.rsplit('}', 1)[-1])
    return model, [k for k in MIXTURE_VISCOSITY_REQUIRED_COEFFS.get(model, ()) if k not in have]


def mixture_viscosity_refusal(rname, db=None):
    """The refusal text for missing coefficients, or None when the set is complete."""
    model, missing = missing_mixture_viscosity_coeffs(rname, db)
    if not missing:
        return None
    where = f" in region '{rname}'" if rname else ''
    return (f"Drift-flux mixture viscosity model '{model}'{where} needs {', '.join(missing)}: OpenFOAM 13 reads "
            f"them from {model}Coeffs with no default ({_MIXTURE_VISCOSITY_SOURCE.get(model, model)}). "
            f"Set them in Models > Multiphase, or choose slurry.")


_drift_validate_before_ff0879 = DriftFluxAdapter.validate


def _drift_validate_coeffs(self, spec):
    errors = list(_drift_validate_before_ff0879(self, spec))
    for region in spec.regions:
        refusal = mixture_viscosity_refusal(region)
        if refusal:
            errors.append(refusal)
    return errors


_drift_validate_coeffs.__wrapped__ = DriftFluxAdapter.validate
DriftFluxAdapter.validate = _drift_validate_coeffs
