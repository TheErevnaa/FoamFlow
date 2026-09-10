# -*- coding: utf-8 -*-
"""Qt-free Surface Film service layer.

Provides preflight, generated-file listing, BC-impact, and numerics-preset
logic that can be tested without Qt and called from FilmDialog.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List


class PreflightSeverity(Enum):
    INFO    = "info"
    WARNING = "warning"
    ERROR   = "error"
    BLOCKED = "blocked"


@dataclass
class PreflightIssue:
    severity: PreflightSeverity
    code: str
    message: str


@dataclass
class SurfaceFilmPreflightResult:
    issues: List[PreflightIssue] = field(default_factory=list)

    def add(self, severity: PreflightSeverity, code: str, message: str) -> None:
        self.issues.append(PreflightIssue(severity, code, message))

    @property
    def ok(self) -> bool:
        return not any(
            i.severity in (PreflightSeverity.ERROR, PreflightSeverity.BLOCKED)
            for i in self.issues
        )

    @property
    def has_errors(self) -> bool:
        return not self.ok

    @property
    def blocked(self) -> bool:
        return any(i.severity == PreflightSeverity.BLOCKED for i in self.issues)

    def errors(self) -> List[PreflightIssue]:
        return [i for i in self.issues if i.severity in (PreflightSeverity.ERROR, PreflightSeverity.BLOCKED)]

    def warnings(self) -> List[PreflightIssue]:
        return [i for i in self.issues if i.severity == PreflightSeverity.WARNING]


# Numerics presets — (maxCo, maxDeltaT, nOuter, nCorr, nNonOrtho, schemes_str, solution_str)
_NUMERICS_PRESETS: dict[str, dict] = {
    'stable': {
        'maxCo': 0.5, 'maxDeltaT': 1e-3, 'nOuterCorrectors': 3,
        'nCorrectors': 2, 'nNonOrthogonalCorrectors': 1,
        'schemes': 'div(phi,delta) Gauss upwind; div(phi,U) Gauss linearUpwind grad(U);',
        'solution': (
            'delta { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0; } '
            'U { solver PBiCGStab; preconditioner DILU; tolerance 1e-7; relTol 0.1; } '
            'p { solver PCG; preconditioner DIC; tolerance 1e-7; relTol 0.1; }'
        ),
    },
    'fast': {
        'maxCo': 1.0, 'maxDeltaT': 1.0, 'nOuterCorrectors': 1,
        'nCorrectors': 1, 'nNonOrthogonalCorrectors': 0,
        'schemes': 'div(phi,delta) Gauss upwind; div(phi,U) Gauss upwind;',
        'solution': (
            'delta { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-6; relTol 0; } '
            'U { solver PBiCGStab; preconditioner DILU; tolerance 1e-6; relTol 0.1; } '
            'p { solver PCG; preconditioner DIC; tolerance 1e-6; relTol 0.1; }'
        ),
    },
    'high_accuracy': {
        'maxCo': 0.2, 'maxDeltaT': 1e-4, 'nOuterCorrectors': 5,
        'nCorrectors': 3, 'nNonOrthogonalCorrectors': 2,
        'schemes': 'div(phi,delta) Gauss linearUpwind grad(delta); div(phi,U) Gauss linearUpwind grad(U);',
        'solution': (
            'delta { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-10; relTol 0; } '
            'U { solver PBiCGStab; preconditioner DILU; tolerance 1e-10; relTol 0; } '
            'p { solver PCG; preconditioner DIC; tolerance 1e-10; relTol 0; }'
        ),
    },
    'thermal_stable': {
        'maxCo': 0.3, 'maxDeltaT': 1e-4, 'nOuterCorrectors': 4,
        'nCorrectors': 2, 'nNonOrthogonalCorrectors': 1,
        'schemes': (
            'div(phi,delta) Gauss upwind; div(phi,U) Gauss linearUpwind grad(U); '
            'div(phi,T) Gauss linearUpwind grad(T);'
        ),
        'solution': (
            'delta { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0; } '
            'U { solver PBiCGStab; preconditioner DILU; tolerance 1e-8; relTol 0.1; } '
            'p { solver PCG; preconditioner DIC; tolerance 1e-8; relTol 0.1; } '
            'T { solver PBiCGStab; preconditioner DILU; tolerance 1e-8; relTol 0.1; }'
        ),
    },
    'coupled_conservative': {
        'maxCo': 0.3, 'maxDeltaT': 1e-4, 'nOuterCorrectors': 4,
        'nCorrectors': 3, 'nNonOrthogonalCorrectors': 2,
        'schemes': 'div(phi,delta) Gauss upwind; div(phi,U) Gauss linearUpwind grad(U);',
        'solution': (
            'delta { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-9; relTol 0; } '
            'U { solver PBiCGStab; preconditioner DILU; tolerance 1e-9; relTol 0; } '
            'p { solver PCG; preconditioner DIC; tolerance 1e-9; relTol 0; }'
        ),
    },
}


class SurfaceFilmService:
    """Qt-free Surface Film logic: preflight, file list, BC impact, numerics presets."""

    PRESET_LABELS = [
        ('stable',             'Stable Default'),
        ('fast',               'Fast / Loose'),
        ('high_accuracy',      'High Accuracy'),
        ('thermal_stable',     'Thermal Film Stable'),
        ('coupled_conservative','Coupled Conservative'),
    ]

    # ── Preflight ─────────────────────────────────────────────────────────────

    def preflight(self, state: dict) -> SurfaceFilmPreflightResult:
        """Run Qt-free preflight checks.

        state keys:
            enabled, solverModule, filmRegionName, sourcePatches,
            fields: {delta, U, p}, material: {density, viscosity, surfaceTension},
            interactions: {filmCloudTransfer: {...}, filmVoFTransfer: {...}},
            boundaries: [{name, p, T, neighborRegion, neighborPatch}, ...],
            energy_model_on, dpm_active, vof_active
        """
        result = SurfaceFilmPreflightResult()
        if not state.get('enabled', False):
            return result

        module = state.get('solverModule', '')
        if not module:
            result.add(PreflightSeverity.ERROR, 'FILM_NO_MODULE',
                       'Surface Film: solver module not set.')

        film_region = state.get('filmRegionName', '').strip()
        if not film_region:
            result.add(PreflightSeverity.ERROR, 'FILM_NO_REGION',
                       'Surface Film: film region name is missing.')

        source = state.get('sourcePatches', '').strip()
        if not source:
            result.add(PreflightSeverity.ERROR, 'FILM_NO_PATCHES',
                       'Surface Film: source wall patches are required.')

        fields = state.get('fields', {})
        try:
            if float(fields.get('delta', 0.0)) <= 0:
                result.add(PreflightSeverity.ERROR, 'FILM_DELTA_ZERO',
                           'Required thickness field "delta" must be greater than zero.')
        except (TypeError, ValueError):
            result.add(PreflightSeverity.ERROR, 'FILM_DELTA_TYPE',
                       'Film "delta" must be a positive number.')

        mat = state.get('material', {})
        for key, label in (('density', 'density'), ('viscosity', 'viscosity'),
                            ('surfaceTension', 'surface tension')):
            try:
                v = float(mat.get(key, 0.0))
                if v <= 0:
                    result.add(PreflightSeverity.WARNING, f'FILM_MAT_{key.upper()}',
                               f'Film {label} should be positive (got {v}).')
            except (TypeError, ValueError):
                result.add(PreflightSeverity.ERROR, f'FILM_MAT_{key.upper()}_TYPE',
                           f'Film {label} must be numeric.')

        is_thermal = (module == 'film')
        if is_thermal and not state.get('energy_model_on', True):
            result.add(PreflightSeverity.BLOCKED, 'FILM_THERMAL_NO_ENERGY',
                       'Thermal film requires the project energy model to be enabled.')

        interactions = state.get('interactions', {})
        cloud = interactions.get('filmCloudTransfer', {})
        if cloud.get('enabled', False):
            if not state.get('dpm_active', False):
                result.add(PreflightSeverity.ERROR, 'FILM_CLOUD_NO_DPM',
                           'Film-cloud transfer requires DPM/Lagrangian models to be active.')
            if not cloud.get('targetCloudRegion', '').strip():
                result.add(PreflightSeverity.ERROR, 'FILM_CLOUD_NO_REGION',
                           'Film-cloud transfer: target cloud region is missing.')

        vof = interactions.get('filmVoFTransfer', {})
        if vof.get('enabled', False):
            if not state.get('vof_active', False):
                result.add(PreflightSeverity.ERROR, 'FILM_VOF_NO_VOF',
                           'Film-VoF transfer requires VoF multiphase flow to be active.')
            if not vof.get('targetVoFRegion', '').strip():
                result.add(PreflightSeverity.ERROR, 'FILM_VOF_NO_REGION',
                           'Film-VoF transfer: target VoF region is missing.')

        for bc in state.get('boundaries', []):
            name = bc.get('name', '')
            if bc.get('p') == 'mappedPressure' or bc.get('T') == 'coupledTemperature':
                if not bc.get('neighborRegion', '').strip() or not bc.get('neighborPatch', '').strip():
                    result.add(PreflightSeverity.ERROR, 'FILM_BC_NO_NEIGHBOR',
                               f"Patch '{name}': mappedPressure/coupledTemperature requires "
                               "neighbor region and patch.")

        return result

    # ── Generated files ───────────────────────────────────────────────────────

    def generated_files(self, solver_module: str, coupling_mode: str,
                        mesh_mode: str, film_region: str = '<film>') -> list[str]:
        """Return list of files generated for the given film configuration."""
        is_thermal = (solver_module == 'film')
        is_coupled = (coupling_mode == 'coupled')
        is_generate = (mesh_mode == 'generate')
        r = film_region

        files = []
        if is_thermal:
            files += [f'constant/{r}/thermophysicalProperties',
                      f'constant/{r}/thermophysicalTransport']
        else:
            files += [f'constant/{r}/physicalProperties']
        files += [f'constant/{r}/momentumTransport']
        if is_coupled:
            files += [f'constant/{r}/fvModels', f'constant/{r}/fvConstraints']
        files += [f'system/{r}/fvSchemes', f'system/{r}/fvSolution']
        files += [f'0.orig/{r}/delta', f'0.orig/{r}/U', f'0.orig/{r}/p']
        files += [f'0.orig/{r}/T  (v13: generated even for isothermal)']
        if is_generate:
            files += ['system/extrudeToRegionMeshDict']
        return files

    # ── BC impact ─────────────────────────────────────────────────────────────

    def bc_impact(self, fields: dict, boundaries: list,
                  solver_module: str) -> dict:
        """Return BcImpactPanel-compatible dict describing film field side effects."""
        is_thermal = (solver_module == 'film')
        required = ['delta', 'U', 'p']
        if is_thermal:
            required.append('T (thermal film)')
        else:
            required.append('T (v13: always generated even for isothermal)')

        boundary_rows = []
        for bc in boundaries:
            name = bc.get('name', '')
            d = bc.get('delta', 'zeroGradient')
            u = bc.get('U', 'noSlip')
            p = bc.get('p', 'zeroGradient')
            t = bc.get('T', 'zeroGradient')
            warnings = []
            if p == 'mappedPressure' and (
                    not bc.get('neighborRegion') or not bc.get('neighborPatch')):
                warnings.append('⚠ mappedPressure: neighbor missing')
            if t == 'coupledTemperature' and (
                    not bc.get('neighborRegion') or not bc.get('neighborPatch')):
                warnings.append('⚠ coupledTemperature: neighbor missing')
            detail = f'delta:{d}  U:{u}  p:{p}  T:{t}'
            if warnings:
                detail += '  ' + '  '.join(warnings)
            boundary_rows.append({
                'name': name,
                'generatedField': 'delta / U / p / T',
                'generatedBoundaryType': detail,
                'pointMotionType': '',
                'body': '',
            })

        return {
            'requiredFields': required,
            'boundaries': boundary_rows,
            'notes': [
                'All film fields generated from GUI state.',
                'Binary-format existing fields cannot be read back (see binary-field note).',
            ],
        }

    # ── Numerics presets ──────────────────────────────────────────────────────

    def numerics_preset(self, key: str) -> dict:
        """Return a numerics dict for the named preset key."""
        return dict(_NUMERICS_PRESETS.get(key, _NUMERICS_PRESETS['stable']))

    def preset_keys(self) -> list[str]:
        return list(_NUMERICS_PRESETS.keys())
