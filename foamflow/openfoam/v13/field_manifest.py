# -*- coding: utf-8 -*-
"""
OpenFOAM v13 Field Manifest.

Provides a declarative registry of all canonical fields required by v13 solver
families. Each V13FieldSpec entry records:
  - canonical_name  : the exact field name as written to the 0/ directory
  - object_pattern  : pattern (may contain <phase>, <species>, <group>)
  - data_class      : OpenFOAM object class written to the file header
  - dimensions      : dimension string written to the file header
  - category        : turbulence | pressure | species | combustion | multiphase |
                       transport | dynamic_mesh | scalar | post
  - gui_panel       : the GUI panel that owns this field's settings
  - authoring_mode  : user_authored | generated_default | model_specific |
                       dynamic_pattern | output_only | deferred
  - applies_to_modules : tuple of solver-module/family strings
  - applies_when    : optional Python-style condition description (informational)

This manifest does NOT replace existing field classes immediately.  It serves as:
  1. Metadata for the audit generator (coverage_decision overlay source).
  2. Authoritative list for adapter field-parity tests.
  3. Future basis for a manifest-driven writer factory.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class V13FieldSpec:
    canonical_name: str
    object_pattern: str
    data_class: str
    dimensions: str
    category: str
    gui_panel: str
    authoring_mode: str
    applies_to_modules: Tuple[str, ...]
    applies_when: str = ""

    def __post_init__(self):
        valid_classes = {
            'volScalarField', 'volVectorField', 'volTensorField',
            'volSymmTensorField', 'pointScalarField', 'pointVectorField',
            'surfaceScalarField',
        }
        valid_authoring = {
            'user_authored', 'generated_default', 'model_specific',
            'dynamic_pattern', 'output_only', 'deferred',
            'solver_conditional',
        }
        valid_categories = {
            'turbulence', 'pressure', 'species', 'combustion', 'multiphase',
            'transport', 'dynamic_mesh', 'scalar', 'post', 'radiation',
        }
        assert self.data_class in valid_classes, (
            f"Unknown data_class '{self.data_class}' for field '{self.canonical_name}'"
        )
        assert self.authoring_mode in valid_authoring, (
            f"Unknown authoring_mode '{self.authoring_mode}' for field '{self.canonical_name}'"
        )
        assert self.category in valid_categories, (
            f"Unknown category '{self.category}' for field '{self.canonical_name}'"
        )


# ---------------------------------------------------------------------------
# V13 FIELD MANIFEST
# ---------------------------------------------------------------------------
V13_FIELD_MANIFEST: Tuple[V13FieldSpec, ...] = (

    # ── Turbulence: viscosity ──────────────────────────────────────────────

    # NOTE: Foundation v13 uses 'nut' universally (both compressible and
    # incompressible). There is no 'mut' field. The previous entry here was
    # based on NextFOAM/Baram conventions and has been removed.
    # See audit §8 Q7 (confidence: high, verified against turbulence_fields.py).

    # ── Turbulence: transport / auxiliary ─────────────────────────────────

    # FA-RG4-6: the former muTilda entry is removed. OpenFOAM 13 SpalartAllmaras
    # reads the kinematic nuTilda MUST_READ for compressible flow as well
    # (src/MomentumTransportModels/momentumTransportModels/RAS/SpalartAllmaras/
    # SpalartAllmaras.C:191-201); no OpenFOAM 13 solver reads muTilda.
    # The 0/muTilda file in tutorials/fluid/pitzDaily is an unused leftover
    # (that case runs kEqn).
    #
    # nuTilda itself is written by the turbulence field writers for every
    # SpalartAllmaras variant (SpalartAllmaras, -DES, -DDES, -IDDES) with
    # dimensions [0 2 -1 0 0 0 0], compressible or not.
    #
    # (These lines keep the line numbers of the entries below unchanged.)
    #


    V13FieldSpec(
        canonical_name='kt',
        object_pattern='kt',
        data_class='volScalarField',
        dimensions='[0 2 -2 0 0 0 0]',
        category='turbulence',
        gui_panel='Setup > Models > Turbulence',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase',),
        applies_when='spec.turbulence_model == "kkLOmega"',
    ),

    V13FieldSpec(
        canonical_name='mu',
        object_pattern='mu',
        data_class='volScalarField',
        dimensions='[1 -1 -1 0 0 0 0]',
        category='transport',
        gui_panel='Setup > Materials',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase',),
        applies_when='spec.dpm_type == "dense"',
    ),

    # ── Turbulence: Euler mixture turbulence ──────────────────────────────

    V13FieldSpec(
        canonical_name='km',
        object_pattern='km',
        data_class='volScalarField',
        dimensions='[0 2 -2 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='model_specific',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_mixture_turbulence == "mixtureKEpsilon"',
    ),

    V13FieldSpec(
        canonical_name='epsilonm',
        object_pattern='epsilonm',
        data_class='volScalarField',
        dimensions='[0 2 -3 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='model_specific',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_mixture_turbulence == "mixtureKEpsilon"',
    ),

    # ── Pressure: buoyant/fire ────────────────────────────────────────────

    V13FieldSpec(
        canonical_name='ph_rgh',
        object_pattern='ph_rgh',
        data_class='volScalarField',
        dimensions='[1 -1 -2 0 0 0 0]',
        category='pressure',
        gui_panel='Setup > Boundary Conditions',
        authoring_mode='model_specific',
        applies_to_modules=(
            'dpm_inert', 'dpm_droplet', 'dpm_combusting',
            'reacting_multicomponent_combustion',
            # FA-A28-13: fluid / isothermalFluid run hydrostaticInitialisation
            'compressible_single_phase', 'compressible_isothermal_single_phase',
            'single_phase_with_energy',
        ),
        applies_when='spec.buoyant_pressure_mode == "ph_rgh"',
    ),

    # ── Species: default / residual ───────────────────────────────────────

    V13FieldSpec(
        canonical_name='Ydefault',
        object_pattern='Ydefault',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='species',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='generated_default',
        applies_to_modules=(
            'dpm_combusting', 'dpm_droplet', 'dpm_inert',
            'euler_euler', 'reacting_multicomponent_combustion',
        ),
        applies_when='spec.species_on or spec.combustion_model != "none"',
    ),

    V13FieldSpec(
        canonical_name='<species>.<phase>',
        object_pattern='<species>.<phase>',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='species',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='dynamic_pattern',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_phase_species_enabled',
    ),

    # ── Combustion: FSD ───────────────────────────────────────────────────

    V13FieldSpec(
        canonical_name='FSDomega',
        object_pattern='FSDomega',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='combustion',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='model_specific',
        applies_to_modules=(
            'dpm_combusting', 'dpm_droplet', 'dpm_inert',
            'reacting_multicomponent_combustion',
        ),
        applies_when='spec.fsd_model_enabled',
    ),

    # ── Combustion: Xi profile fields ─────────────────────────────────────

    V13FieldSpec(
        canonical_name='egr',
        object_pattern='egr',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='combustion',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='model_specific',
        applies_to_modules=('premixed_combustion',),
        # egr is part of the field set for ALL inhomogeneous variants: the
        # stratified tutorial is `inhomogeneousMixture` (not EGR) yet ships
        # 0/egr.orig and its setFields seeds egr. Narrowing egr to EGR-only
        # (rev-3 P0) regresses that parity; verified 2026-07-01.
        applies_when='spec.premixed_xi_mixture_type in ("inhomogeneous", "leanInhomogeneous", "inhomogeneousEGR")',
    ),

    V13FieldSpec(
        canonical_name='ft',
        object_pattern='ft',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='combustion',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='model_specific',
        applies_to_modules=('premixed_combustion',),
        applies_when='spec.premixed_xi_mixture_type in ("inhomogeneous", "leanInhomogeneous", "inhomogeneousEGR")',
    ),

    V13FieldSpec(
        canonical_name='fu',
        object_pattern='fu',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='combustion',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='model_specific',
        applies_to_modules=('premixed_combustion',),
        applies_when='spec.premixed_xi_mixture_type in ("inhomogeneous", "leanInhomogeneous", "inhomogeneousEGR")',
    ),

    # ── Multiphase Euler: granular temperature ────────────────────────────

    V13FieldSpec(
        canonical_name='Theta.<phase>',
        object_pattern='Theta.<phase>',
        data_class='volScalarField',
        dimensions='[0 2 -2 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='dynamic_pattern',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_kinetic_theory_enabled',
    ),

    # ── Multiphase Euler: PBE / IATE ──────────────────────────────────────

    V13FieldSpec(
        canonical_name='f.<phase>',
        object_pattern='f.<phase>',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='dynamic_pattern',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_pbe_enabled',
    ),

    V13FieldSpec(
        canonical_name='fDefault.<phase>',
        object_pattern='fDefault.<phase>',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='dynamic_pattern',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_pbe_enabled',
    ),

    V13FieldSpec(
        canonical_name='kappai.<phase>',
        object_pattern='kappai.<phase>',
        data_class='volScalarField',
        dimensions='[0 -1 0 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='dynamic_pattern',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_iate_enabled',
    ),

    V13FieldSpec(
        canonical_name='kappaDefault.<phase>',
        object_pattern='kappaDefault.<phase>',
        data_class='volScalarField',
        dimensions='[0 -1 0 0 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='dynamic_pattern',
        applies_to_modules=('euler_euler',),
        applies_when='spec.euler_iate_enabled',
    ),

    # ── Dynamic Mesh ──────────────────────────────────────────────────────

    V13FieldSpec(
        canonical_name='pointMotionU',
        object_pattern='pointMotionU',
        data_class='pointVectorField',
        dimensions='[0 1 -1 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=(
            'compressible_isothermal_single_phase', 'incompressible_single_phase',
            'density_based_compressible',
        ),
        applies_when='spec.dynamic_mesh_enabled and motionSolver velocityLaplacian',
    ),

    V13FieldSpec(
        canonical_name='pointMotionUx',
        object_pattern='pointMotionUx',
        data_class='pointScalarField',
        dimensions='[0 1 -1 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase', 'compressible_isothermal_single_phase', 'density_based_compressible'),
        applies_when='spec.dynamic_mesh_enabled and motionSolver velocityComponentLaplacian (component x; y/z -> pointMotionUy/Uz)',
    ),

    # ── Phase/material temperature ────────────────────────────────────────

    V13FieldSpec(
        canonical_name='T.<phase>',
        object_pattern='T.<phase>',
        data_class='volScalarField',
        dimensions='[0 0 0 1 0 0 0]',
        category='multiphase',
        gui_panel='Setup > Models > Multiphase',
        authoring_mode='model_specific',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'single_phase_with_energy',
        ),
        applies_when='spec.solid_phase_temperature_enabled',
    ),

    # ── P3 scalar/tracer/post ─────────────────────────────────────────────

    V13FieldSpec(
        canonical_name='flueGas',
        object_pattern='flueGas',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='scalar',
        gui_panel='Setup > Models > Species-Combustion',
        authoring_mode='deferred',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'single_phase_with_energy',
        ),
        applies_when='spec.stack_plume_workflow_enabled',
    ),

    V13FieldSpec(
        canonical_name='tracer',
        object_pattern='tracer',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='scalar',
        gui_panel='Solution > Initialization',
        authoring_mode='user_authored',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'incompressible_single_phase', 'single_phase_with_energy',
        ),
        applies_when='spec.scalar_transport_tracers contains "tracer"',
    ),

    V13FieldSpec(
        canonical_name='tracer.<phase>',
        object_pattern='tracer.<phase>',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='scalar',
        gui_panel='Solution > Initialization',
        authoring_mode='user_authored',
        applies_to_modules=('vof_cavitation', 'vof_two_phase'),
        applies_when='spec.vof_tracer_enabled',
    ),

    V13FieldSpec(
        canonical_name='s',
        object_pattern='s',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='scalar',
        gui_panel='Solution > Initialization',
        authoring_mode='user_authored',
        applies_to_modules=('incompressible_single_phase',),
        applies_when='spec.scalar_transport_tracers contains "s"',
    ),

    V13FieldSpec(
        canonical_name='phi',
        object_pattern='phi',
        data_class='surfaceScalarField',
        dimensions='[0 3 -1 0 0 0 0]',
        category='post',
        gui_panel='Results > Function Objects',
        authoring_mode='output_only',
        applies_to_modules=('incompressible_single_phase',),
        applies_when='special_case_scalar_transport_seed',
    ),

    V13FieldSpec(
        canonical_name='Phi',
        object_pattern='Phi',
        data_class='volScalarField',
        dimensions='[0 2 -1 0 0 0 0]',
        category='post',
        gui_panel='Results > Function Objects',
        authoring_mode='output_only',
        applies_to_modules=('compressible_vof', 'vof_cavitation', 'vof_two_phase'),
        applies_when='special_case_potential_flow',
    ),

    V13FieldSpec(
        canonical_name='mag(U)',
        object_pattern='mag(U)',
        data_class='volScalarField',
        dimensions='[0 1 -1 0 0 0 0]',
        category='post',
        gui_panel='Results > Function Objects',
        authoring_mode='output_only',
        applies_to_modules=('density_based_compressible',),
        applies_when='post_processing_expression',
    ),

    # ── Radiation ─────────────────────────────────────────────────────────

    V13FieldSpec(
        canonical_name='G',
        object_pattern='G',
        data_class='volScalarField',
        dimensions='[1 0 -3 0 0 0 0]',
        category='radiation',
        gui_panel='Setup > Models > Radiation',
        authoring_mode='solver_conditional',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'single_phase_with_energy',
        ),
        applies_when='spec.radiation_model == "p1"',
    ),

    V13FieldSpec(
        canonical_name='IDefault',
        object_pattern='IDefault',
        data_class='volScalarField',
        dimensions='[1 0 -3 0 0 0 0]',
        category='radiation',
        gui_panel='Setup > Models > Radiation',
        authoring_mode='solver_conditional',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'single_phase_with_energy',
        ),
        applies_when='spec.radiation_model == "fvdom"',
    ),

    # The per-ray intensity fields are NOT a FoamFlow output. v13 names them
    # ILambda_<rayId>_<bandId> (radiativeIntensityRay.C:180-186) and reads them
    # only when present, falling back to IDefault. FoamFlow used to write
    # ILambda0..N behind a writeExplicitIntensityFields switch -- a keyword that
    # does not exist in Foundation v13 at all -- so the files were written under
    # names v13 never looks for and never read (findings RAD-C-03, RAD-C-14).
    # IDefault above is the field that actually carries the intensity input.

    V13FieldSpec(
        canonical_name='soot',
        object_pattern='soot',
        data_class='volScalarField',
        dimensions='[0 0 0 0 0 0 0]',
        category='radiation',
        gui_panel='Setup > Models > Radiation',
        authoring_mode='solver_conditional',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'single_phase_with_energy',
        ),
        applies_when='spec.soot_model == "mixtureFraction"',
    ),

    V13FieldSpec(
        canonical_name='qr',
        object_pattern='qr',
        data_class='volScalarField',
        dimensions='[1 0 -3 0 0 0 0]',
        category='radiation',
        gui_panel='Setup > Models > Radiation',
        authoring_mode='solver_conditional',
        applies_to_modules=(
            'compressible_single_phase', 'conjugate_heat_transfer',
            'single_phase_with_energy',
        ),
        applies_when='spec.radiation_model == "viewfactor"',
    ),

    # ── Dynamic Mesh: the other component point fields ────────────────────
    # pointMotionUx sits with pointMotionU above; v13 builds the name from the
    # mover's component ("pointMotionU" + cmpt, "pointDisplacement" + cmpt).

    V13FieldSpec(
        canonical_name='pointMotionUy',
        object_pattern='pointMotionUy',
        data_class='pointScalarField',
        dimensions='[0 1 -1 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase', 'compressible_isothermal_single_phase', 'density_based_compressible'),
        applies_when='spec.dynamic_mesh_enabled and motionSolver velocityComponentLaplacian (component y)',
    ),

    V13FieldSpec(
        canonical_name='pointMotionUz',
        object_pattern='pointMotionUz',
        data_class='pointScalarField',
        dimensions='[0 1 -1 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase', 'compressible_isothermal_single_phase', 'density_based_compressible'),
        applies_when='spec.dynamic_mesh_enabled and motionSolver velocityComponentLaplacian (component z)',
    ),

    V13FieldSpec(
        canonical_name='pointDisplacementx',
        object_pattern='pointDisplacementx',
        data_class='pointScalarField',
        dimensions='[0 1 0 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase', 'compressible_isothermal_single_phase', 'density_based_compressible'),
        applies_when='spec.dynamic_mesh_enabled and motionSolver displacementComponentLaplacian (component x)',
    ),

    V13FieldSpec(
        canonical_name='pointDisplacementy',
        object_pattern='pointDisplacementy',
        data_class='pointScalarField',
        dimensions='[0 1 0 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase', 'compressible_isothermal_single_phase', 'density_based_compressible'),
        applies_when='spec.dynamic_mesh_enabled and motionSolver displacementComponentLaplacian (component y)',
    ),

    V13FieldSpec(
        canonical_name='pointDisplacementz',
        object_pattern='pointDisplacementz',
        data_class='pointScalarField',
        dimensions='[0 1 0 0 0 0 0]',
        category='dynamic_mesh',
        gui_panel='Setup > Dynamic Mesh',
        authoring_mode='model_specific',
        applies_to_modules=('incompressible_single_phase', 'compressible_isothermal_single_phase', 'density_based_compressible'),
        applies_when='spec.dynamic_mesh_enabled and motionSolver displacementComponentLaplacian (component z)',
    ),
)


def get_manifest() -> Tuple[V13FieldSpec, ...]:
    """Return the full field manifest tuple."""
    return V13_FIELD_MANIFEST


def get_fields_for_module(module_key: str) -> Tuple[V13FieldSpec, ...]:
    """Return all field specs that apply to the given solver module/family."""
    return tuple(s for s in V13_FIELD_MANIFEST if module_key in s.applies_to_modules)


def get_fields_by_category(category: str) -> Tuple[V13FieldSpec, ...]:
    """Return all field specs in the given category."""
    return tuple(s for s in V13_FIELD_MANIFEST if s.category == category)


def get_field_spec(canonical_name: str) -> V13FieldSpec | None:
    """Return the spec for a given canonical field name, or None."""
    for spec in V13_FIELD_MANIFEST:
        if spec.canonical_name == canonical_name:
            return spec
    return None
