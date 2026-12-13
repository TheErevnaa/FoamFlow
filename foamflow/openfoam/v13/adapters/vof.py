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

        return files   # FA-A27-3: v13 never opens constant/thermophysicalTransport for a VoF module

    @staticmethod
    def _phaseTurbulence(spec: CaseSpec, region: str):
        """[(openfoam phase name, model key)] for the phases of an
        VoF region that carry their own RAS/LES model; empty by default.

        AUD-013: compressibleVoF builds phaseCompressible models per phase
        (compressibleInterPhaseTransportModel.C), which read the same
        k/epsilon/omega/nut.<phase> fields, so the compressible case is no
        longer skipped."""
        from foamflow.coredb.stress_model_db import StressModelDB
        out = []
        for mid in [RegionDB.getMaterial(region)] + list(RegionDB.getSecondaryMaterials(region)):
            model = StressModelDB.effectivePhaseTurbulence(mid)
            if model:
                out.append((MaterialDB.getOpenfoamName(mid), model))
        return out

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        # FA-A27-7: the incompressible VoF modules build p NO_READ from p_rgh (incompressibleVoF.C:60-71)
        fields = ["U", "p", "p_rgh"] if spec.compressible else ["U", "p_rgh"]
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
            # FA-A27-3: v13 reads T MUST_READ and writes T.<phase> itself
            # (compressibleTwoPhaseVoFMixture.C:62-72, 107-130)
            fields.append("T")

        from foamflow.openfoam.v13.turbulence_fields import get_adapter_turbulence_fields
        fields.extend(get_adapter_turbulence_fields(spec, region))

        # MA-016: <field>.<phase> for a phase with its own RAS/LES model
        for name, model in self._phaseTurbulence(spec, region):
            from foamflow.openfoam.boundary_conditions.phase_turbulence_fields import PHASE_MODEL_FIELDS
            fields.extend(f"{f}.{name}" for f in PHASE_MODEL_FIELDS[model])

        # sigma.<phase> (viscoelastic extra-stress) for Maxwell/Giesekus phases.
        from foamflow.coredb.stress_model_db import StressModelDB
        for mid in [primary] + secondaries:
            if StressModelDB.needsStressField(mid):
                name = MaterialDB.getOpenfoamName(mid)
                fld = f"sigma.{name}"
                if fld not in fields:
                    fields.append(fld)

        return fields + [n for n in _compressible_phase_species_fields(spec, region, None, None, None)[1] if n not in fields]  # T8-S2 SP-007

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
            P(reg_prop, time, processor_no, "p_rgh"),
            PointDisplacement(reg_prop, time, processor_no)
        ]
        if spec.compressible:       # FA-A27-7: incompressible VoF builds p NO_READ from p_rgh
            fields.insert(1, P(reg_prop, time, processor_no, "p"))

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
            elif StressModelDB.needsLambdaField(mid) and StressModelDB.isPerPhaseMomentumTransport(region):
                # FA-RL1-16: lambdaThixotropic:lambda.<phase> (lambdaThixotropic.C:78-90)
                from foamflow.openfoam.boundary_conditions.thixotropic_lambda import ThixotropicLambda
                fields.append(ThixotropicLambda(reg_prop, time, processor_no, MaterialDB.getOpenfoamName(mid)))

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

        # MA-016: k/epsilon/omega/nut.<phase> for a phase with its own RAS/LES model
        from foamflow.openfoam.boundary_conditions.phase_turbulence_fields import phaseTurbulenceFieldObjects
        for name, model in self._phaseTurbulence(spec, region):
            fields.extend(phaseTurbulenceFieldObjects(model, reg_prop, time, processor_no, name))

        return fields + _compressible_phase_species_fields(spec, region, reg_prop, time, processor_no)[0]  # T8-S2 SP-007

    def required_keywords(self, spec: CaseSpec) -> dict:
        return {
            "constant/phaseProperties": ["phases"],
            "system/fvSolution": ["PIMPLE"]
        }


# T8-S2 SP-007 (RX2 probe mp_cvof_gasmix_T): a compressibleVoF phase whose material is
# a mixture is written as heRhoThermo / multicomponentMixture (physicalProperties.<phase>),
# whose constructor reads every specie's mass fraction <specie>.<phase>, else
# Ydefault.<phase> (v13 run: "cannot find file 0/Ydefault.<phase>" without them).
# compressibleVoF solves no specie equation, so the phase keeps the composition the
# region stores (coredb_reader.mixture_composition). Called from the two `return fields`
# lines of VOFAdapter (line-neutral); defined last so no cited line moves.
def _compressible_phase_species_fields(spec, region, reg_prop, time, processor_no):
    from foamflow.coredb.coredb_reader import mixture_composition
    from foamflow.openfoam.boundary_conditions.generic_field import SpeciesQualifiedField
    from foamflow.openfoam.boundary_conditions.ydefault import Ydefault
    out, names = [], []
    if not spec.compressible:
        return out, names
    db = CoreDBReader()
    primary = RegionDB.getMaterial(region)
    for mid in [primary] + list(RegionDB.getSecondaryMaterials(region)):
        species = MaterialDB.getSpecies(mid)
        if not species:
            continue
        name = MaterialDB.getOpenfoamName(mid)
        comp = {str(m): float(y) for m, y in mixture_composition(db, mid, region)}
        total = sum(comp.values()) or 1.0
        for sid, sname in species.items():
            names.append(f'{sname}.{name}')
            if reg_prop is not None:
                out.append(SpeciesQualifiedField(
                    reg_prop, time, processor_no, species_name=sname, phase_name=name,
                    initial_value=comp.get(str(sid), 0.0) / total,
                    mixture_mid=mid, specie_mid=sid, primary_mixture=(str(mid) == str(primary))))
        names.append(f'Ydefault.{name}')
        if reg_prop is not None:
            yd = Ydefault(reg_prop, time, processor_no)
            yd._header['object'] = f'Ydefault.{name}'
            out.append(yd)
    return out, names


# ---- FF-0885 (appended; no cited line of VOFAdapter moves) ----------------------------------------------
# FF-0885: no VoF module reads constant/thermophysicalTransport or 0/alphat.<phase>: compressibleVoF's transport
# model passes word::null and takes kappaEff = kappa + rho*Cp*nut (compressibleInterPhaseThermophysicalTransport
# Model.C:33-40, :46-89); compressibleMultiphaseVoF uses alphaEff(nut) (thermophysicalPredictor.C:42); no
# compressibleVoF tutorial ships either. Neither is written, and the ThermophysicalTransport writer's refusals no
# longer block a VoF Generate over a file v13 never opens. lambdaThixotropic:lambda.<phase>, written by
# field_objects under the same gate (lambdaThixotropic.C:78-90 MUST_READ), is listed as required.
_vof_writer_objects_before_ff0885 = VOFAdapter.writer_objects
_vof_field_objects_before_ff0885 = VOFAdapter.field_objects
_vof_required_initial_fields_before_ff0885 = VOFAdapter.required_initial_fields


def _vof_writer_objects(self, spec, region):
    return [w for w in _vof_writer_objects_before_ff0885(self, spec, region)
            if not isinstance(w, ThermophysicalTransport)]


def _vof_field_objects(self, spec, region, time, processor_no=None):
    return [f for f in _vof_field_objects_before_ff0885(self, spec, region, time, processor_no)
            if not (isinstance(f, PhaseQualifiedField) and getattr(f, '_base_name', None) == 'alphat')]


def _vof_required_initial_fields(self, spec, region):
    from foamflow.coredb.stress_model_db import StressModelDB
    fields = _vof_required_initial_fields_before_ff0885(self, spec, region)
    if StressModelDB.isPerPhaseMomentumTransport(region):
        for mid in [RegionDB.getMaterial(region)] + list(RegionDB.getSecondaryMaterials(region)):
            if not StressModelDB.needsStressField(mid) and StressModelDB.needsLambdaField(mid):
                name = f'lambdaThixotropic:lambda.{MaterialDB.getOpenfoamName(mid)}'
                if name not in fields:
                    fields.append(name)
    return fields


for _name, _fn in (('writer_objects', _vof_writer_objects), ('field_objects', _vof_field_objects),
                   ('required_initial_fields', _vof_required_initial_fields)):
    _fn.__wrapped__ = getattr(VOFAdapter, _name)
    setattr(VOFAdapter, _name, _fn)


# ---- FF-0882: constant/hRef (VoFSolver.C:122 builds buoyancy; buoyancy.C:48-58 reads hRef, default 0) -------
_vof_writer_objects_before_ff0882 = VOFAdapter.writer_objects
_vof_required_constant_files_before_ff0882 = VOFAdapter.required_constant_files


def _vof_writer_objects_href(self, spec, region):
    from foamflow.openfoam.v13.adapters import base as _base
    return list(_vof_writer_objects_before_ff0882(self, spec, region)) + _base.multiphase_href_writers(region)


def _vof_required_constant_files_href(self, spec):
    from foamflow.openfoam.v13.adapters import base as _base
    return list(_vof_required_constant_files_before_ff0882(self, spec)) + (
        ['hRef'] if _base.multiphase_href_written() else [])


_vof_writer_objects_href.__wrapped__ = VOFAdapter.writer_objects
_vof_required_constant_files_href.__wrapped__ = VOFAdapter.required_constant_files
VOFAdapter.writer_objects = _vof_writer_objects_href
VOFAdapter.required_constant_files = _vof_required_constant_files_href


# ---- FF-0875 (MRMP lane Z2): parcel clouds of a compressibleVoF region (VoFClouds) -----------------------------
# Lane A refused every thermo/reacting/spray cloud here (vof_thermo_cloud_refusal) while physicalProperties.<phase>
# carried no liquids/solids. The carrier phase now carries them (phase_physical_properties.withCarrierCloudTables),
# so a thermoCloud runs, as tutorial multiRegion/film/cylinderVoF does. What v13 still cannot run on a VoF carrier
# phase is refused here with its reason:
# - reactingCloud, sprayCloud and reactingMultiphaseCloud build their species transfer from the carrier's species
#   (ReactingCloud.C:95, composition().carrier()), which exist only for a multicomponent carrier thermo and abort
#   otherwise ("carrier requested, but object is not allocated", CompositionModel.C:104-113); and compressibleVoF
#   solves no species equations, VoFClouds takes only the rho, he and U sources (VoFClouds.C:95-98).
_VOF_SPECIES_CLOUD_TYPES_FF0875 = ('reactingMulticomponentParcel', 'reactingParcel', 'sprayParcel')


def vof_cloud_refusal(rname):
    """The refusal text when a compressibleVoF region carries a parcel cloud v13 cannot run on a VoF carrier
    phase, else None."""
    from foamflow.openfoam.v13.vof_clouds import _solver_module
    if _solver_module(rname) != 'compressibleVoF':
        return None
    try:
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
    except Exception:
        return None
    if not props.enabled:
        return None
    bad = sorted({c.cloud_type for c in (props.clouds or [])
                  if getattr(c, 'framework', '') != 'v13Lagrangian'
                  and getattr(c, 'cloud_type', None) in _VOF_SPECIES_CLOUD_TYPES_FF0875})
    if not bad:
        return None
    where = f" in region '{rname}'" if rname else ''
    return (f"compressibleVoF{where} cannot run a {', '.join(bad)} cloud: OpenFOAM 13 builds its species "
            f"transfer from the carrier phase's species (ReactingCloud.C:95), which a VoF phase does not solve "
            f"(VoFClouds applies only the rho, energy and U sources, VoFClouds.C:95-98; a pure carrier phase stops "
            f"with 'carrier requested, but object is not allocated', CompositionModel.C:104-113). Accepted with "
            f"compressibleVoF: a kinematic, colliding or thermodynamic parcel cloud (thermoCloud, as tutorial "
            f"multiRegion/film/cylinderVoF).")


_vof_validate_before_ff0875 = VOFAdapter.validate


def _vof_validate_clouds(self, spec):
    errors = list(_vof_validate_before_ff0875(self, spec))
    for region in spec.regions:
        refusal = vof_cloud_refusal(region)
        if refusal:
            errors.append(refusal)
    return errors


_vof_validate_clouds.__wrapped__ = VOFAdapter.validate
VOFAdapter.validate = _vof_validate_clouds
