# -*- coding: utf-8 -*-
from typing import List, Optional, Any
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.case_spec import CaseSpec
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.openfoam.v13.adapters.fluid import FluidAdapter
from foamflow.openfoam.v13.adapters.incompressible_fluid import IncompressibleFluidAdapter
from foamflow.openfoam.v13.adapters.single_phase_energy import SinglePhaseEnergyAdapter
from foamflow.openfoam.v13.adapters.solid import SolidAdapter
from foamflow.openfoam.v13.adapters.film import FilmAdapter
from foamflow.openfoam.v13.adapters.multicomponent_fluid import MulticomponentFluidAdapter

class ConjugateHeatTransferAdapter(SolverFamilyAdapter):
    """Adapter for conjugate_heat_transfer cases dispatching to region adapters."""

    def __init__(self):
        self._fluid_adapter = FluidAdapter()
        self._incompressible_fluid_adapter = IncompressibleFluidAdapter()
        self._single_phase_energy_adapter = SinglePhaseEnergyAdapter()
        self._solid_adapter = SolidAdapter()
        self._film_adapter = FilmAdapter("isothermal_film_coupled")
        self._multicomponent_fluid_adapter = MulticomponentFluidAdapter(
            "reacting_multicomponent_combustion")

    @staticmethod
    def _is_multicomponent_region(region: str) -> bool:
        """True when the region's assigned material is a multicomponent mixture.

        A CHT fluid region carrying a mixture material is a species-transport /
        combustion region (e.g. reverseBurner's gas region), so it must be
        authored by the multicomponent adapter — which writes the species thermo
        plus combustionProperties/chemistryProperties/reactions — rather than the
        plain compressible FluidAdapter (which authors none of those)."""
        try:
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.base.material.material import MaterialType
            mid = RegionDB.getMaterial(region)
            return mid is not None and MaterialDB.getType(mid) == MaterialType.MIXTURE
        except Exception:
            return False

    @property
    def family_key(self) -> str:
        return "conjugate_heat_transfer"

    def get_region_adapter(self, spec: CaseSpec, region: str) -> SolverFamilyAdapter:
        role = spec.region_roles.get(region, 'fluid')
        if role == 'solid':
            return self._solid_adapter
        elif role == 'film':
            return self._film_adapter
        elif spec.compressible:
            if self._is_multicomponent_region(region):
                return self._multicomponent_fluid_adapter
            return self._fluid_adapter
        elif spec.energy_on:
            return self._single_phase_energy_adapter
        else:
            return self._incompressible_fluid_adapter

    def required_constant_files(self, spec: CaseSpec) -> List[str]:
        # The base required files, but check_manifest delegates per-region
        return []

    def required_system_files(self, spec: CaseSpec) -> List[str]:
        return ["controlDict", "fvSchemes", "fvSolution"]

    def required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
        adapter = self.get_region_adapter(spec, region)
        return adapter.required_initial_fields(spec, region)

    def forbidden_files(self, spec: CaseSpec) -> List[str]:
        return ["transportProperties", "thermophysicalProperties"]

    def validate(self, spec: CaseSpec) -> List[str]:
        errors = []
        if len(spec.regions) < 2:
            errors.append("Conjugate heat transfer requires at least two regions.")
        
        has_fluid = any(spec.region_roles.get(r) == 'fluid' for r in spec.regions)
        has_solid_or_film = any(spec.region_roles.get(r) in ('solid', 'film') for r in spec.regions)
        if not (has_fluid and has_solid_or_film):
            errors.append("Conjugate heat transfer requires at least one fluid region and one solid/film region.")
            
        return errors

    def writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
        adapter = self.get_region_adapter(spec, region)
        return adapter.writer_objects(spec, region)

    def field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
        adapter = self.get_region_adapter(spec, region)
        return adapter.field_objects(spec, region, time, processor_no)
