# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.film_physical_properties import FilmPhysicalProperties
from foamflow.openfoam.constant.film_momentum_transport import FilmMomentumTransport
from foamflow.openfoam.constant.fv_models_film import FvModelsFilm
from foamflow.openfoam.constant.fv_constraints_film import FvConstraintsFilm
from foamflow.openfoam.boundary_conditions.delta import Delta
from foamflow.openfoam.boundary_conditions.u import U
from foamflow.openfoam.boundary_conditions.p import P
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.models_db import ModelsDB, FilmModel

class FilmAdapter(SolverFamilyAdapter):
    """Adapter for thin film solvers (isothermalFilm, coupled film)."""

    def __init__(self, family_key: str):
        self._family_key = family_key

    @property
    def family_key(self) -> str:
        return self._family_key

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        is_thermal = (spec.solver_module == "film" or ModelsDB.getFilmModel() == FilmModel.THERMAL)
        if is_thermal:
            files = ["thermophysicalProperties", "thermophysicalTransport"]
        else:
            files = ["physicalProperties"]
        
        files.append("momentumTransport")
        if "coupled" in self._family_key:
            files.append("fvModels")
            files.append("fvConstraints")
        return files

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = (get_backend() == OpenFoamBackend.OPENFOAM_V13)
        is_thermal = (spec.solver_module == "film" or ModelsDB.getFilmModel() == FilmModel.THERMAL)
        if is_thermal or is_v13:
            return ["delta", "U", "p", "T"]
        return ["delta", "U", "p"]

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        is_thermal = (spec.solver_module == "film" or ModelsDB.getFilmModel() == FilmModel.THERMAL)
        if is_thermal:
            return ["transportProperties", "physicalProperties"]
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
        for key, label in (
            ('density', 'liquid density'),
            ('viscosity', 'liquid viscosity'),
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
        is_thermal = (spec.solver_module == "film" or ModelsDB.getFilmModel() == FilmModel.THERMAL)
        writers = []
        
        if is_thermal:
            from foamflow.openfoam.constant.thermophysical_properties import ThermophysicalProperties
            from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
            writers.append(ThermophysicalProperties(region))
            writers.append(ThermophysicalTransport(region))
        else:
            writers.append(FilmPhysicalProperties(region))

        writers.append(FilmMomentumTransport(region))
        
        if "coupled" in self._family_key:
            writers.append(FvModelsFilm(region))
            writers.append(FvConstraintsFilm(region))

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
        is_thermal = (spec.solver_module == "film" or ModelsDB.getFilmModel() == FilmModel.THERMAL)
        if is_thermal or is_v13:
            from foamflow.openfoam.boundary_conditions.t import T
            fields.append(T(reg_prop, time, processor_no))
            
        return fields
