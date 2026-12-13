# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.film_physical_properties import FilmPhysicalProperties
from foamflow.openfoam.constant.film_momentum_transport import FilmMomentumTransport
from foamflow.openfoam.constant.fv_models_film import FvModelsFilm
from foamflow.openfoam.boundary_conditions.delta import Delta
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.models_db import ModelsDB, FilmModel

def _film_is_thermal(spec):
    """FA-A46-2: the stored film model decides; the family module `film` of
    the coupled family no longer turns an isothermal film thermal."""
    model = ModelsDB.getFilmModel()
    if model == FilmModel.ISOTHERMAL:
        return False
    return model == FilmModel.THERMAL or spec.solver_module == "film"


class FilmAdapter(SolverFamilyAdapter):
    """Adapter for thin film solvers (isothermalFilm, coupled film)."""

    def __init__(self, family_key: str):
        self._family_key = family_key

    @property
    def family_key(self) -> str:
        return self._family_key

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        # v13 film region (multiRegion/film tutorials): constant/<film>/physicalProperties,
        # thermal or isothermal, and no thermophysicalProperties / thermophysicalTransport
        files = ["physicalProperties"]

        files.append("momentumTransport")
        if "coupled" in self._family_key:
            files.append("fvModels")  # FF-0880: no film fvConstraints (v13 reads system/fvConstraints, fvConstraints.C:42-52)
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = (get_backend() == OpenFoamBackend.OPENFOAM_V13)
        is_thermal = _film_is_thermal(spec)
        # FF-0880: plus the 0/<film> fields of the stored laminar model (field_objects below)
        from foamflow.openfoam.v13.film_laminar_models import field_names as _film_laminar_names
        if is_thermal or is_v13:
            return ["delta", "U", "p", "T"] + _film_laminar_names()
        return ["delta", "U", "p"] + _film_laminar_names()

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        # WB-118: thermal or isothermal, a v13 film region (multiRegion/film/*
        # tutorials) holds constant/<film>/physicalProperties and no legacy
        # thermophysicalProperties/thermophysicalTransport.
        return ["transportProperties", "thermophysicalProperties", "mechanicalProperties", "thermalProperties", "thermophysicalTransport"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        params = ModelsDB.getFilmParams()
        film_region = params.get('filmRegionName', '').strip()
        film_patch = params.get('sourcePatches', '').strip()

        if not film_region:
            errors.append("Thin film requires a film region name.")
        elif film_region not in spec.regions:
            errors.append(f'Thin film region "{film_region}" does not exist in the case regions.')
        if not film_patch:
            errors.append("Thin film requires a film source patch name.")

        mat = ModelsDB.getFilmMaterial()
        # DFX-E9 / DFX-E10: the film viscosity and density are not offered and
        # nothing writes them (v13 liquid.C:74 takes rho and mu from the liquid
        # species), so they are not checked.
        for key, label in (
            ('surfaceTension', 'surface tension'),
        ):
            try:
                value = float(mat.get(key, 0.0))
                if value <= 0:
                    errors.append(f"Thin film {label} must be greater than zero.")
            except Exception:
                errors.append(f"Thin film {label} must be a numeric value.")

        if "coupled" in self._family_key and spec.case_type != "multi_region":
            errors.append("Coupled film requires a multi-region case.")

        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        writers = []

        # WB-118: the thermal film region used to get the legacy
        # thermophysicalProperties/thermophysicalTransport pair, which the CHT
        # family forbids (FF-0100 deleted it) while the solver needs
        # constant/<film>/physicalProperties. Every v13 film tutorial carries
        # physicalProperties (thermoType, mixture, sigma, deltaWet) and no
        # thermophysicalTransport, for the thermal and isothermal module alike.
        writers.append(FilmPhysicalProperties(region))

        writers.append(FilmMomentumTransport(region))
        
        if "coupled" in self._family_key:
            writers.append(FvModelsFilm(region))

        params = ModelsDB.getFilmParams()
        if params.get('meshMode') == 'generate':
            from foamflow.openfoam.system.extrude_to_region_mesh_dict import ExtrudeToRegionMeshDict
            writers.append(ExtrudeToRegionMeshDict())
            
        return writers

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        fields = [
            Delta(reg_prop, time, processor_no),
            U(reg_prop, time, processor_no),
            P(reg_prop, time, processor_no, "p")
        ]
        
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = (get_backend() == OpenFoamBackend.OPENFOAM_V13)
        is_thermal = _film_is_thermal(spec)
        if is_thermal or is_v13:
            from foamflow.openfoam.boundary_conditions.t import T
            fields.append(T(reg_prop, time, processor_no))
        # GAP-V05-40..44: sigma (Maxwell.C:143-153) / lambdaThixotropic:lambda (lambdaThixotropic.C:76-85)
        from foamflow.openfoam.v13.film_laminar_models import field_objects as _film_laminar_fields
        fields.extend(_film_laminar_fields(reg_prop, time, processor_no))
            
        return fields
