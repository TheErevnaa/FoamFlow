# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.constant.solid_physical_properties import SolidPhysicalProperties
from foamflow.openfoam.boundary_conditions.d_displacement import DDisplacement
from foamflow.openfoam.boundary_conditions.t import T
from foamflow.coredb.coredb_reader import CoreDBReader

class SolidDisplacementAdapter(SolverFamilyAdapter):
    """Adapter for solidDisplacement cases (structural mechanics)."""

    @property
    def family_key(self) -> str:
        return "solid_displacement"

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        return ["physicalProperties"]

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        fields = ["D", "T"]
        return fields

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        """FF-0100. `thermophysicalTransport` is fatal BECAUSE IT EXISTS.

        `solidThermophysicalTransportModel::New()` branches on
        `header.headerOk()`: file absent selects the default `isotropic` model
        and the run proceeds; file present does
        `IOdictionary(header).lookup("model")` at TOP level, with no default
        and no `readIfPresent`, so the fluid shape
        (`simulationType RAS; RAS { model eddyDiffusivity; }`) is a hard stop:

            keyword model is undefined in dictionary
                ".../constant/thermophysicalTransport"

        v13's own two solidDisplacement tutorials (plateHole, beamEndLoad)
        ship `constant/` containing `physicalProperties` and nothing else,
        which is the same statement made by the people who wrote the solver.

        `momentumTransport` and `radiationProperties` are the same class of
        leftover. They are NOT claimed to be individually fatal -- the run dies
        on the transport dict first, so their effect is untested -- but this
        solver reads neither, and a dict the solver cannot read has no business
        in the case it is handed.
        """
        return ["transportProperties", "thermophysicalProperties",
                "mechanicalProperties", "thermalProperties",
                "momentumTransport", "thermophysicalTransport",
                "radiationProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if not spec.solid_regions:
            errors.append("Solid displacement solver requires at least one solid region.")
        for rname in spec.regions:
            role = spec.region_roles.get(rname)
            if role != 'solid':
                errors.append(f'solidDisplacement region "{rname}" must use a solid material.')

        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        return [SolidPhysicalProperties(region)]

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        db = CoreDBReader()
        reg_prop = db.getRegionProperties(region)
        fields = [
            DDisplacement(reg_prop, time, processor_no),
            T(reg_prop, time, processor_no)
        ]
        return fields


# ---- FF-0769 (restored 12-04, amendment 6): constant/<region>/g for hydrostaticDisplacement ----------------------
# A structural region of a multi-region case with a hydrostatic boundary reads g from its own constant/ (the
# buoyancyForce entry, buoyancyForce.C:76-86). G writes the case's operating-conditions gravity (never a FoamFlow
# value; a case with gravity off or unset is refused first, case_generator.structuralHydrostaticError). A
# single-region case already writes constant/g at the case root. Appended so no register-cited line moves.
_writer_objects_without_g = SolidDisplacementAdapter.writer_objects


def _writer_objects_with_g(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
    files = list(_writer_objects_without_g(self, spec, region))
    if region and len(getattr(spec, 'regions', None) or []) > 1:
        from foamflow.openfoam.constant.fv_models_constant import hydrostatic_g_region
        if hydrostatic_g_region(CoreDBReader(), region):
            from foamflow.openfoam.constant.g import G
            files.append(G(region))
    return files


_writer_objects_with_g.__wrapped__ = _writer_objects_without_g
SolidDisplacementAdapter.writer_objects = _writer_objects_with_g
