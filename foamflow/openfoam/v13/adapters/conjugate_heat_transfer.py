# -*- coding: utf-8 -*-
from typing import List, Optional, Any; from foamflow.openfoam.generation_report import writer_fault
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
        except Exception as exc:
            writer_fault('conjugate_heat_transfer._is_multicomponent_region', exc); return False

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


# T8-S1 (D2, D3, SP-005). The region adapter is chosen FROM the module the
# shared rule (coredb/region_solver_rule.py) names, the module controlDict
# regionSolvers writes; it is never re-derived from flowType or the energy
# switch. v13: each module's constructor fixes what the region reads --
#   multicomponentFluid -> fluidMulticomponentThermo (multicomponentFluid.C:49)
#   fluid               -> fluidThermo (isothermalFluid.C:93): a thermoType,
#                          so never the incompressible (viscosityModel) writer,
#                          even with the energy switch off (fluid.C:56 solves
#                          energy; the GUI turns energy on for every
#                          multi-region mesh, window_steps_vf4.py:185-198)
#   XiFluid             -> psiuMulticomponentThermo (XiFluid.C:49)
#   isothermalFilm/film -> g, delta (isothermalFilm.C:307,378)
# A spec built without region_solver_modules (hand-built in a test) keeps the
# role-based choice above.
_get_region_adapter_by_role = ConjugateHeatTransferAdapter.get_region_adapter


def _get_region_adapter_by_module(self, spec: CaseSpec, region: str) -> SolverFamilyAdapter:
    module = (getattr(spec, 'region_solver_modules', None) or {}).get(region)
    if module is None:
        return _get_region_adapter_by_role(self, spec, region)
    if module == 'solid':
        return self._solid_adapter
    if module in ('isothermalFilm', 'film'):
        return self._film_adapter
    if module == 'multicomponentFluid':
        return self._multicomponent_fluid_adapter
    if module == 'XiFluid':
        if not hasattr(self, '_xi_fluid_adapter'):
            from foamflow.openfoam.v13.adapters.xi_fluid import XiFluidAdapter
            self._xi_fluid_adapter = XiFluidAdapter()
        return self._xi_fluid_adapter
    return self._fluid_adapter if spec.compressible else self._single_phase_energy_adapter


_get_region_adapter_by_module.__wrapped__ = _get_region_adapter_by_role
ConjugateHeatTransferAdapter.get_region_adapter = _get_region_adapter_by_module


# ---- MRMP / FF-0841: a multiphase region of a multi-region case ---------------------------------------
# foamMultiRun builds every region from the module regionSolvers names for it (regionSolvers.C:122-158), and
# each module reads constant/<region>/ of its own mesh. A fluid region whose multiphase model is on runs its
# multiphase module (coredb/region_solver_rule.py a4 table), so the CHT adapter dispatches it to the family
# adapter of that module. The family adapters read the case-level spec (spec.compressible, spec.regions,
# spec.euler_pbe_enabled, ...); they get a REGION VIEW of the spec: the same spec with the facts of that region
# (its module, family, compressibility, multiphase model, PBE / phase-species gates) and regions = [region].
# Appended so no register-cited line moves.
import copy as _copy  # noqa: E402

#: The family adapter of each multiphase region module (the registry family keys of the single-region case).
MULTIPHASE_MODULE_FAMILIES = {
    'incompressibleVoF': 'vof_two_phase',
    'incompressibleMultiphaseVoF': 'vof_multiphase',
    'compressibleVoF': 'compressible_vof',
    'compressibleMultiphaseVoF': 'compressible_multiphase_vof',
    'incompressibleDriftFlux': 'drift_flux',
    'multiphaseEuler': 'euler_euler',
}


def region_spec(spec: CaseSpec, region: str) -> CaseSpec:
    """The spec as region ``region`` sees it: ``spec`` itself for a single-phase / solid / film region, else a
    shallow copy carrying the multiphase region's own facts (see the block comment above)."""
    module = (getattr(spec, 'region_solver_modules', None) or {}).get(region)
    family = MULTIPHASE_MODULE_FAMILIES.get(module)
    if family is None:
        return spec
    from foamflow.coredb.region_solver_rule import MODULE_FACTS
    from foamflow.openfoam.v13.case_spec import COMPRESSIBLE_REGION_MODULES
    view = _copy.copy(spec)
    facts = MODULE_FACTS.get(module)

    def by_region(name, default):
        return (getattr(spec, name, None) or {}).get(region, default)

    for name, value in (
            ('regions', [region]),
            ('region_roles', {region: spec.region_roles.get(region, 'fluid')}),
            ('fluid_regions', [region]), ('solid_regions', []), ('film_regions', []),
            ('solver_module', module),
            ('physics_family', family),
            ('compressible', module in COMPRESSIBLE_REGION_MODULES),
            ('energy_on', bool(spec.energy_on and facts is not None and facts.solves_energy)),
            ('multiphase_model', by_region('multiphase_model_by_region', spec.multiphase_model)),
            ('euler_pbe_enabled', bool(by_region('euler_pbe_by_region', False))),
            ('euler_phase_species_enabled', bool(by_region('euler_phase_species_by_region', False))),
            ('mrmp_region_view_of', region)):
        object.__setattr__(view, name, value)
    return view


def _multiphase_region_adapter(self, module):
    cache = self.__dict__.setdefault('_mrmp_region_adapters', {})
    if module not in cache:
        family = MULTIPHASE_MODULE_FAMILIES[module]
        if module == 'multiphaseEuler':
            from foamflow.openfoam.v13.adapters.multiphase_euler import MultiphaseEulerAdapter
            cache[module] = MultiphaseEulerAdapter()
        elif module == 'incompressibleDriftFlux':
            from foamflow.openfoam.v13.adapters.drift_flux import DriftFluxAdapter
            cache[module] = DriftFluxAdapter()
        else:
            from foamflow.openfoam.v13.adapters.vof import VOFAdapter
            cache[module] = VOFAdapter(family)
    return cache[module]


_get_region_adapter_single_phase = ConjugateHeatTransferAdapter.get_region_adapter


def _get_region_adapter_with_multiphase(self, spec: CaseSpec, region: str) -> SolverFamilyAdapter:
    module = (getattr(spec, 'region_solver_modules', None) or {}).get(region)
    if module in MULTIPHASE_MODULE_FAMILIES:
        return _multiphase_region_adapter(self, module)
    return _get_region_adapter_single_phase(self, spec, region)


_get_region_adapter_with_multiphase.__wrapped__ = _get_region_adapter_single_phase
ConjugateHeatTransferAdapter.get_region_adapter = _get_region_adapter_with_multiphase


def _cht_required_initial_fields(self, spec: CaseSpec, region: str) -> List[str]:
    return self.get_region_adapter(spec, region).required_initial_fields(region_spec(spec, region), region)


def _cht_writer_objects(self, spec: CaseSpec, region: str) -> List[DictionaryFile]:
    return self.get_region_adapter(spec, region).writer_objects(region_spec(spec, region), region)


def _cht_field_objects(self, spec: CaseSpec, region: str, time: str, processor_no: Optional[int] = None) -> List[Any]:
    return self.get_region_adapter(spec, region).field_objects(region_spec(spec, region), region, time,
                                                               processor_no)


ConjugateHeatTransferAdapter.region_spec = staticmethod(region_spec)
ConjugateHeatTransferAdapter.required_initial_fields = _cht_required_initial_fields
ConjugateHeatTransferAdapter.writer_objects = _cht_writer_objects
ConjugateHeatTransferAdapter.field_objects = _cht_field_objects


# ---- FF-0886: every region's own checks ---------------------------------------------------------------
# ConjugateHeatTransferAdapter.validate checked only the region roles, so the film, fluid, multicomponent,
# solid and multiphase region adapters' own checks never ran (pre_launch_lint, page_rules) and v13 stopped at
# run time instead. Each region adapter now judges its own region, from the spec as that region sees it: the
# multiphase view (region_spec), or for a single-phase / solid / film region a view whose flow type and energy
# are those of the module regionSolvers runs there (the case flow type is not a per-region setting). Messages
# shared by several regions are reported once.
def _validation_view(spec: CaseSpec, region: str) -> CaseSpec:
    view = region_spec(spec, region)
    if view is not spec:
        return view
    module = (getattr(spec, 'region_solver_modules', None) or {}).get(region)
    if not module:
        return spec
    from foamflow.coredb.region_solver_rule import MODULE_FACTS
    from foamflow.openfoam.v13.case_spec import COMPRESSIBLE_REGION_MODULES
    facts = MODULE_FACTS.get(module)
    role = spec.region_roles.get(region)
    view = _copy.copy(spec)
    for name, value in (
            ('regions', [region]),
            ('region_roles', {region: role}),
            ('fluid_regions', [region] if role == 'fluid' else []),
            ('solid_regions', [region] if role == 'solid' else []),
            ('film_regions', [region] if role == 'film' else []),
            ('solver_module', module),
            ('compressible', module in COMPRESSIBLE_REGION_MODULES),
            ('energy_on', bool(spec.energy_on and facts is not None and facts.solves_energy)),
            ('mrmp_region_view_of', region)):
        object.__setattr__(view, name, value)
    return view


_cht_validate_roles = ConjugateHeatTransferAdapter.validate


def _cht_validate(self, spec: CaseSpec) -> List[str]:
    errors = list(_cht_validate_roles(self, spec))
    for region in spec.regions:
        view = _validation_view(spec, region)
        # the adapter of the module the view names: a `fluid` region of an incompressible case is judged by
        # the fluid adapter, not by single_phase_with_energy, which refuses the compressible view (MRMP-LAND)
        adapter = self.get_region_adapter(view, region)
        if adapter is None or adapter is self:
            continue
        for message in adapter.validate(view):
            if message not in errors:
                errors.append(message)
    return errors


_cht_validate.__wrapped__ = _cht_validate_roles
ConjugateHeatTransferAdapter.validate = _cht_validate


# ---- FF-0769: a structural solid region of a multi-region case ------------------------------------------------
# A solid region that regionSolvers names solidDisplacement (region_solver_rule.region_solver_module) is written by
# the solidDisplacement family adapter: constant/<r>/physicalProperties as solidDisplacementThermo
# (solidDisplacementThermo.C:45-49), 0/<r>/D and 0/<r>/T, and the region's own fvSchemes / fvSolution. Its
# forbidden constant files (thermophysicalTransport and the other dicts solidDisplacement cannot read) are pruned
# from that region only (CaseGenerator; region_forbidden_files). Appended so no register-cited line moves.
_get_region_adapter_without_structural = ConjugateHeatTransferAdapter.get_region_adapter


def _structural_region_adapter(self):
    if '_ff0769_structural_adapter' not in self.__dict__:
        from foamflow.openfoam.v13.adapters.solid_displacement import SolidDisplacementAdapter
        self._ff0769_structural_adapter = SolidDisplacementAdapter()
    return self._ff0769_structural_adapter


def _get_region_adapter_with_structural(self, spec: CaseSpec, region: str) -> SolverFamilyAdapter:
    if (getattr(spec, 'region_solver_modules', None) or {}).get(region) == 'solidDisplacement':
        return _structural_region_adapter(self)
    return _get_region_adapter_without_structural(self, spec, region)


_get_region_adapter_with_structural.__wrapped__ = _get_region_adapter_without_structural
ConjugateHeatTransferAdapter.get_region_adapter = _get_region_adapter_with_structural


def region_forbidden_files(self, spec: CaseSpec) -> dict:
    """{region: [file]} the region's own adapter forbids under constant/<region>/, for the regions whose adapter
    is not the plain solid / fluid one (today: the structural regions)."""
    out = {}
    for region in spec.regions:
        if (getattr(spec, 'region_solver_modules', None) or {}).get(region) == 'solidDisplacement':
            out[region] = list(_structural_region_adapter(self).forbidden_files(spec))
    return out


ConjugateHeatTransferAdapter.region_forbidden_files = region_forbidden_files
