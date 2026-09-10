# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, Union
import yaml

logger = logging.getLogger(__name__)

class ImplementationLevel(Enum):
    L0_MISSING = 'L0_missing'
    L1_CATALOG_NEEDED = 'L1_catalog_needed'
    L2_RESOLVER_CATALOG_PARTIAL = 'L2_resolver_catalog_partial'
    L3_GUI_REACHABLE_PARTIAL = 'L3_gui_reachable_partial'
    L4_HIDDEN_PARTIAL = 'L4_hidden_partial'
    L5_PARITY_CANDIDATE = 'L5_parity_candidate'
    L6_PARITY_COMPLETE = 'L6_parity_complete'
    B_BOGUS_OR_WRONG = 'B_bogus_or_wrong'

class ImplementationWave(Enum):
    WAVE1 = 'wave1'
    WAVE2 = 'wave2'
    WAVE3 = 'wave3'
    UNSUPPORTED = 'unsupported'

@dataclass(frozen=True)
class SolverCommand:
    executable: str
    solver_module: Optional[str] = None
    extra_args: tuple[str, ...] = ()
    controldict_application: str = 'foamRun'
    physics_family: str = ''

    @property
    def is_multi_run(self) -> bool:
        return self.executable == 'foamMultiRun'

    def command_args(self) -> list[str]:
        args = []
        if self.solver_module and not self.is_multi_run:
            args.extend(['-solver', self.solver_module])
        args.extend(self.extra_args)
        return args

    def legacy_solver_name(self) -> str:
        return self.controldict_application

@dataclass
class PhysicsFamily:
    key: str
    solver_module: str
    executable: str
    controldict_application: str
    status: Union[ImplementationLevel, ImplementationWave]
    requires: list[dict]
    notes: str = ''
    extra_args: list[str] = field(default_factory=list)
    support_reason: str = ''
    blocking_work: str = ''
    gui_reachable: bool = False
    adapter: bool = False
    golden_tested: bool = False
    runtime_tested: bool = False
    known_gaps: list[str] = field(default_factory=list)

@dataclass
class ResolutionDiagnostics:
    selected_family: Optional[str]
    solver_command: Optional[SolverCommand]
    ignored_active_models: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    success: bool = True

class CapabilityRegistry:
    _instance: Optional['CapabilityRegistry'] = None
    _DEFAULT_REGISTRY_PATH = (
        Path(__file__).resolve().parents[2]
        / 'resources' / 'configurations' / 'openfoam_v13_registry.yaml'
    )

    def __init__(self, registry_path: Optional[Path] = None):
        self._path = registry_path or self._DEFAULT_REGISTRY_PATH
        self._data: dict = {}
        self._families: dict[str, PhysicsFamily] = {}
        self._gui_constraints: dict = {}
        self._load()

    @classmethod
    def instance(cls, registry_path: Optional[Path] = None) -> 'CapabilityRegistry':
        if cls._instance is None:
            cls._instance = cls(registry_path)
        return cls._instance

    @classmethod
    def reset(cls):
        cls._instance = None

    def _load(self):
        with open(self._path, 'r', encoding='utf-8') as f:
            self._data = yaml.safe_load(f)

        for key, entry in self._data.get('physics_families', {}).items():
            status_str = entry.get('status', 'unsupported')
            try:
                status_val = ImplementationLevel(status_str)
            except ValueError:
                try:
                    status_val = ImplementationWave(status_str)
                except ValueError:
                    status_val = ImplementationLevel.L0_MISSING

            self._families[key] = PhysicsFamily(
                key=key,
                solver_module=entry.get('solver_module', ''),
                executable=entry['executable'],
                controldict_application=entry.get('controldict_application', entry['executable']),
                status=status_val,
                requires=entry.get('requires', []),
                notes=entry.get('notes', ''),
                extra_args=entry.get('extra_args', []),
                support_reason=entry.get('support_reason', ''),
                blocking_work=entry.get('blocking_work', ''),
                gui_reachable=entry.get('gui_reachable', False),
                adapter=entry.get('adapter', False),
                golden_tested=entry.get('golden_tested', False),
                runtime_tested=entry.get('runtime_tested', False),
                known_gaps=entry.get('known_gaps', []),
            )
        self._gui_constraints = self._data.get('gui_constraints', {})

    @property
    def backend(self) -> str:
        return self._data.get('backend', 'unknown')

    def get_family(self, key: str) -> Optional[PhysicsFamily]:
        return self._families.get(key)

    def is_feature_visible(self, feature_key: str) -> bool:
        constraint = self._gui_constraints.get(feature_key, {})
        return constraint.get('visible', True)

    def _make_command(self, family: PhysicsFamily) -> SolverCommand:
        from foamflow.openfoam.solver import SolverNotFound
        status = family.status
        is_unsupported = False
        if isinstance(status, ImplementationLevel):
            if status in (ImplementationLevel.L0_MISSING, ImplementationLevel.L1_CATALOG_NEEDED,
                          ImplementationLevel.L2_RESOLVER_CATALOG_PARTIAL, ImplementationLevel.B_BOGUS_OR_WRONG):
                is_unsupported = True
        elif isinstance(status, ImplementationWave):
            if status == ImplementationWave.UNSUPPORTED:
                is_unsupported = True

        if is_unsupported:
            raise SolverNotFound(
                f"Solver for family '{family.key}' is currently unsupported/not-yet-wired. "
                f"Blocking reason: {family.blocking_work}",
                family=family
            )

        return SolverCommand(
            executable=family.executable,
            solver_module=family.solver_module,
            controldict_application=family.controldict_application,
            physics_family=family.key,
        )

    def resolve_with_diagnostics(self, *, is_multi_region: bool, multiphase_model: str,
                                 num_phases: int, cavitation: bool, dpm_type: str,
                                 energy_on: bool, compressible: bool,
                                 is_transient: bool, solver_algorithm: str = 'pressure_based',
                                 combustion_model: str = 'off', film_model: str = 'off',
                                 dense_collision_model: str = 'dem',
                                 solid_analysis: str = 'thermal',
                                 species_on: bool = False) -> ResolutionDiagnostics:
        conflicts = []
        warnings = []
        ignored_active_models = []

        # Conflict check 1: Density-based requirements
        if solver_algorithm == 'density_based':
            if not compressible or not energy_on:
                conflicts.append("Density-based solver requires compressible flow and active energy settings.")

        # Conflict check 2: DPM and Multiphase simultaneity
        if multiphase_model != 'off' and dpm_type != 'none':
            conflicts.append("DPM and Multiphase modeling cannot be enabled simultaneously.")

        # Conflict check 3: Combustion and Multiphase simultaneity
        if combustion_model not in ('off', 'none', '') and multiphase_model != 'off':
            conflicts.append("Reacting flows are not supported with multiphase modeling.")

        # Conflict check 4: Premixed requirements
        if combustion_model == 'premixed' and (not compressible or not energy_on):
            conflicts.append("Premixed combustion requires compressible flow and active energy settings.")

        # Track active models and determine ignored ones
        active_list = []
        active_list.append(('Film', film_model != 'off'))
        active_list.append(('CHT', is_multi_region))
        active_list.append(('DPM', dpm_type != 'none'))
        active_list.append(('Combustion', combustion_model not in ('off', 'none', '')))
        active_list.append(('Multiphase', multiphase_model != 'off'))
        active_list.append(('Structural', solid_analysis == 'structural'))

        chosen = None
        for name, active in active_list:
            if active:
                if chosen is None:
                    chosen = name
                else:
                    ignored_active_models.append(name)

        if ignored_active_models:
            warnings.append(f"Ignored active model(s) due to resolution priority: {', '.join(ignored_active_models)}")

        if conflicts:
            return ResolutionDiagnostics(
                selected_family=None,
                solver_command=None,
                ignored_active_models=ignored_active_models,
                warnings=warnings,
                conflicts=conflicts,
                success=False
            )

        family_key = None
        family = None

        # 0.5 NEW: Film model
        if film_model == 'isothermal':
            if is_multi_region:
                family_key = 'isothermal_film_coupled'
            else:
                family_key = 'isothermal_film_standalone'
            family = self._families.get(family_key)

        # 1. Multi-region (CHT)
        elif is_multi_region:
            family_key = 'conjugate_heat_transfer'
            family = self._families.get(family_key)

        # 2. DPM
        elif dpm_type == 'dense':
            collision = 'colliding' if dense_collision_model == 'dem' else dense_collision_model
            family_key = f'dpm_dense_{collision}'
            family = self._families.get(family_key)
            if family is None:
                # An unknown collision model must not silently compose a
                # non-existent family key (e.g. 'dpm_dense_none') and surface as
                # the opaque "No solver module found" — fall back to the
                # colliding (DEM) family and say so.
                family_key = 'dpm_dense_colliding'
                family = self._families.get(family_key)
                warnings.append(
                    f"Unknown dense collision model '{dense_collision_model}'; "
                    f"using the colliding (DEM) dense-particle solver.")
        # An INERT (kinematic) cloud does NOT constrain the solver: in v13 a
        # Lagrangian cloud is an fvModel, so it rides on whatever solver the rest
        # of the physics selects. v13 ships plain-solver cloud cases —
        # fluid/stackPlume and incompressibleFluid/{hopperParticles,
        # mixerVesselHorizontal2DParticles}. Only a cloud that exchanges SPECIES
        # with the carrier needs multicomponentFluid, so fall through unless
        # species are actually on (droplet/combusting/dense keep their families).
        elif dpm_type == 'inert' and species_on:
            family_key = 'dpm_inert'
            family = self._families.get(family_key)
        elif dpm_type == 'droplet':
            family_key = 'dpm_droplet'
            family = self._families.get(family_key)
        elif dpm_type == 'combusting':
            family_key = 'dpm_combusting'
            family = self._families.get(family_key)

        # 2.5 NEW: Premixed combustion
        elif combustion_model == 'premixed':
            family_key = 'premixed_combustion'
            family = self._families.get(family_key)

        elif combustion_model not in ('off', 'none', ''):
            family_key = 'reacting_multicomponent_combustion'
            family = self._families.get(family_key)

        # 3. Multiphase VoF
        elif multiphase_model == 'compressibleVoF':
            if num_phases > 2:
                family_key = 'compressible_multiphase_vof'
            else:
                family_key = 'compressible_vof'
            family = self._families.get(family_key)

        elif multiphase_model == 'volumeOfFluid':
            if compressible and num_phases > 2:
                family_key = 'compressible_multiphase_vof'
            elif compressible:
                family_key = 'compressible_vof'
            elif num_phases > 2:
                family_key = 'vof_multiphase'
            elif cavitation:
                family_key = 'vof_cavitation'
            else:
                family_key = 'vof_two_phase'
            family = self._families.get(family_key)

        # 3b. Euler-Euler Multiphase
        elif multiphase_model == 'eulerEuler':
            family_key = 'euler_euler'
            family = self._families.get(family_key)

        # 3c. Drift Flux
        elif multiphase_model == 'driftFlux':
            family_key = 'drift_flux'
            family = self._families.get(family_key)

        # 3.9 Structural Solid analysis
        elif solid_analysis == 'structural':
            family_key = 'solid_displacement'
            family = self._families.get(family_key)

        # 3.95 Species transport without chemistry (membrane): a mixture region
        # still needs the multicomponentFluid solver — plain `fluid` has no Yi
        # equations. Placed AFTER the multiphase branches so per-phase-species
        # Euler cases (titaniaSynthesis) keep their multiphase solver.
        elif species_on:
            family_key = 'reacting_multicomponent_combustion'
            family = self._families.get(family_key)

        # 4. Single-phase
        else:
            if energy_on:
                if compressible:
                    if solver_algorithm == 'density_based':
                        family_key = 'density_based_compressible'
                    else:
                        family_key = 'compressible_single_phase'
                else:
                    family_key = 'single_phase_with_energy'
            else:
                if compressible:
                    family_key = 'compressible_isothermal_single_phase'
                else:
                    family_key = 'incompressible_single_phase'
            family = self._families.get(family_key)

        if family:
            try:
                cmd = self._make_command(family)
                return ResolutionDiagnostics(
                    selected_family=family_key,
                    solver_command=cmd,
                    ignored_active_models=ignored_active_models,
                    warnings=warnings,
                    conflicts=conflicts,
                    success=True
                )
            except Exception as e:
                conflicts.append(str(e))
                return ResolutionDiagnostics(
                    selected_family=family_key,
                    solver_command=None,
                    ignored_active_models=ignored_active_models,
                    warnings=warnings,
                    conflicts=conflicts,
                    success=False
                )

        conflicts.append("No solver module found matching physics configuration.")
        return ResolutionDiagnostics(
            selected_family=None,
            solver_command=None,
            ignored_active_models=ignored_active_models,
            warnings=warnings,
            conflicts=conflicts,
            success=False
        )

    def resolve(self, *, is_multi_region: bool, multiphase_model: str,
                num_phases: int, cavitation: bool, dpm_type: str,
                energy_on: bool, compressible: bool,
                is_transient: bool, solver_algorithm: str = 'pressure_based',
                combustion_model: str = 'off', film_model: str = 'off',
                dense_collision_model: str = 'dem',
                solid_analysis: str = 'thermal',
                species_on: bool = False) -> SolverCommand:
        from foamflow.openfoam.solver import SolverNotFound

        diag = self.resolve_with_diagnostics(
            is_multi_region=is_multi_region, multiphase_model=multiphase_model,
            num_phases=num_phases, cavitation=cavitation, dpm_type=dpm_type,
            energy_on=energy_on, compressible=compressible,
            is_transient=is_transient, solver_algorithm=solver_algorithm,
            combustion_model=combustion_model, film_model=film_model,
            dense_collision_model=dense_collision_model,
            solid_analysis=solid_analysis,
            species_on=species_on
        )
        if not diag.success or not diag.solver_command:
            raise SolverNotFound(diag.conflicts[0] if diag.conflicts else "No solver module found matching physics configuration.")
        return diag.solver_command


def format_solver_command(command: SolverCommand) -> str:
    """Format a SolverCommand into a human-readable shell execution string."""
    if command.is_multi_run:
        try:
            from foamflow.coredb.coredb import CoreDB
            from foamflow.coredb.models_db import ModelsDB
            db = CoreDB()
            regions = db.getRegions()
            if regions:
                region_solvers = []
                film_region = ModelsDB.getFilmParams().get('filmRegionName', 'film')
                for rname in regions:
                    material_id = db.getValue(f'.//regions/region[name="{rname}"]/material')
                    phase = db.getValue(f'.//materials/material[@mid="{material_id}"]/phase') if material_id else 'fluid'
                    if film_region and rname == film_region:
                        region_solver = 'film'
                    elif phase == 'solid':
                        solid_analysis = db.getValue('/models/structuralModels/analysisType') or 'thermal'
                        if solid_analysis == 'structural':
                            region_solver = 'solidDisplacement'
                        else:
                            region_solver = 'solid'
                    else:
                        region_solver = 'fluid'
                    
                    if rname:
                        region_solvers.append(f"{rname}:{region_solver}")
                    else:
                        region_solvers.append(region_solver)
                return f"foamMultiRun ({', '.join(region_solvers)})"
        except Exception:
            # Best-effort decoration only: without a readable region list the
            # plain "foamMultiRun" label below is still correct, so this must
            # never propagate out of a formatter. Logged rather than swallowed
            # so a malformed regions/material tree is still traceable.
            logger.debug("Could not resolve per-region solvers for the "
                         "foamMultiRun label", exc_info=True)
        return "foamMultiRun"
    
    args = command.command_args()
    args_str = f" {' '.join(args)}" if args else ""
    return f"{command.executable}{args_str}"
