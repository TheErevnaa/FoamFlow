# -*- coding: utf-8 -*-
"""
FOAMFlow Lagrangian Case Writer — OpenFOAM v13

Implements the full DPM v13 plan phases 1-5:
  Phase 1  — Multi-injection models + all size distributions
  Phase 2  — Patch interaction (localInteraction, standardWallInteraction, rebound)
  Phase 3  — Full particle forces (drag, lift, brownian, virtualMass, pressureGradient)
  Phase 4  — Spray sub-models (breakup, atomization, stochastic collision)
  Phase 5  — Cloud function objects (particleTracks, particleCollector, particleErosion)
"""

import os
from .lagrangian_fields import LagrangianFieldsWriter
from .lagrangian_physical_properties import LagrangianPhysicalPropertiesWriter
from .lagrangian_models import LagrangianModelsWriter
from .lagrangian_schemes import LagrangianSchemesWriter
from .lagrangian_solution import LagrangianSolutionWriter
from .lagrangian_cloud_fv_model import LagrangianCloudFvModelWriter
from .lagrangian_cloud_function import LagrangianCloudFunctionWriter


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1 helpers — Size distributions
# ─────────────────────────────────────────────────────────────────────────────

def _build_size_distribution(coeffs: dict) -> dict:
    """
    Build the sizeDistribution sub-dict from injection coefficients.

    The GUI stores size distribution data under ``coeffs['sizeDistribution']``
    as a plain dict with keys ``type`` and the relevant parameters.
    If nothing is stored the writer falls back to a mono-disperse fixed value.

    Supported OF13 types:
      fixedValue, uniform, RosinRammler, massRosinRammler, normal,
      exponential, general
    """
    sd = coeffs.get('sizeDistribution', {}) if coeffs else {}
    dist_type = sd.get('type', 'fixedValue') if sd else 'fixedValue'

    if dist_type == 'fixedValue':
        return {
            'type': 'fixedValue',
            'fixedValueDistribution': {
                'value': sd.get('value', coeffs.get('d', 1e-4) if coeffs else 1e-4)
            }
        }
    elif dist_type == 'uniform':
        return {
            'type': 'uniform',
            'uniformDistribution': {
                'minValue': sd.get('minValue', 5e-5),
                'maxValue': sd.get('maxValue', 1.5e-4),
            }
        }
    elif dist_type == 'RosinRammler':
        return {
            'type': 'RosinRammler',
            'RosinRammlerDistribution': {
                'minValue': sd.get('minValue', 5e-5),
                'maxValue': sd.get('maxValue', 2e-4),
                'lambda': sd.get('lambda', 1e-4),
                'n': sd.get('n', 3.5),
            }
        }
    elif dist_type == 'massRosinRammler':
        return {
            'type': 'massRosinRammler',
            'massRosinRammlerDistribution': {
                'minValue': sd.get('minValue', 5e-5),
                'maxValue': sd.get('maxValue', 2e-4),
                'lambda': sd.get('lambda', 1e-4),
                'n': sd.get('n', 3.5),
            }
        }
    elif dist_type == 'normal':
        return {
            'type': 'normal',
            'normalDistribution': {
                'mu': sd.get('mu', 1e-4),
                'sigma': sd.get('sigma', 1e-5),
                'minValue': sd.get('minValue', 5e-5),
                'maxValue': sd.get('maxValue', 2e-4),
            }
        }
    elif dist_type == 'exponential':
        return {
            'type': 'exponential',
            'exponentialDistribution': {
                'lambda': sd.get('lambda', 1e-4),
                'minValue': sd.get('minValue', 5e-5),
                'maxValue': sd.get('maxValue', 5e-4),
            }
        }
    elif dist_type == 'general':
        # Tabulated PDF: list of (d, pdf) pairs stored as a FOAM table string
        table_str = sd.get('distribution', '((0 0)(1e-4 1)(2e-4 0))')
        return {
            'type': 'general',
            'generalDistribution': {
                'distribution': table_str,
            }
        }
    else:
        # Unknown type — fall through to fixed value
        return {
            'type': 'fixedValue',
            'fixedValueDistribution': {
                'value': sd.get('value', 1e-4)
            }
        }


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1 helpers — Injection model writers
# ─────────────────────────────────────────────────────────────────────────────

def _build_manual_injection(model_name: str, coeffs: dict, clouds_dir: str,
                             cloud_name: str) -> dict:
    """Write manualInjection model dict and associated positions file."""
    positions_file_name = f'{cloud_name}Positions'
    positions_file_path = os.path.join(clouds_dir, positions_file_name)
    positions_raw = coeffs.get('positions', '')
    if not positions_raw or str(positions_raw).strip() in ('', '()'):
        positions_raw = '()'
    positions_content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       vectorField;
    location    "constant";
    object      {positions_file_name};
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

{positions_raw}
"""
    with open(positions_file_path, 'w', encoding='utf-8') as f:
        f.write(positions_content)

    return {
        'type': 'manualInjection',
        'positionsFile': f'"{positions_file_name}"',
        'U0': coeffs.get('particleVelocity', '(0 0 0)'),
        'SOI': coeffs.get('SOI', 0),
        'massTotal': coeffs.get('massTotal', 0),
        'uniformParcelSize': 'nParticle',
        'nParticle': coeffs.get('nParticle', 1),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


def _build_patch_injection(model_name: str, coeffs: dict) -> dict:
    """Write patchInjection model dict."""
    return {
        'type': 'patchInjection',
        'patch': coeffs.get('patch', coeffs.get('patchName', 'inlet')),
        'U0': coeffs.get('particleVelocity', '(0 0 0)'),
        'SOI': coeffs.get('SOI', 0),
        'duration': coeffs.get('duration', 1.0),
        'massTotal': coeffs.get('massTotal', 0),
        'uniformParcelSize': 'nParticle',
        'nParticle': coeffs.get('nParticle', 1),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


def _build_cone_nozzle_injection(model_name: str, coeffs: dict) -> dict:
    """Write coneNozzleInjection model dict."""
    flow_type = coeffs.get('flowType', 'constantVelocity')
    d = {
        'type': 'coneNozzleInjection',
        'injectionMethod': coeffs.get('injectionMethod', 'disc'),
        'flowType': flow_type,
        'position': coeffs.get('position', '(0 0 0)'),
        'direction': coeffs.get('direction', '(0 0 1)'),
        'thetaInner': f"constant {coeffs.get('thetaInner', 0)}",
        'thetaOuter': f"constant {coeffs.get('thetaOuter', 30)}",
        'outerDiameter': coeffs.get('outerDiameter', 0.002),
        'innerDiameter': coeffs.get('innerDiameter', 0.0),
        'omega': f"constant {coeffs.get('omega', 0)}",
        'SOI': coeffs.get('SOI', 0),
        'duration': coeffs.get('duration', 1.0),
        'massTotal': coeffs.get('massTotal', 0),
        'uniformParcelSize': 'nParticle',
        'nParticle': coeffs.get('nParticle', 1),
        'sizeDistribution': _build_size_distribution(coeffs),
    }
    if flow_type == 'constantVelocity':
        d['UMag'] = coeffs.get('UMag', 1.0)
    elif flow_type == 'pressureDrivenVelocity':
        d['Pinj'] = f"constant {coeffs.get('Pinj', 1e5)}"
    elif flow_type == 'flowRateAndDischarge':
        d['Cd'] = f"constant {coeffs.get('Cd', 0.9)}"
    return d


def _build_cone_injection(model_name: str, coeffs: dict) -> dict:
    """Write coneInjection (simple cone, no nozzle hydraulics) model dict."""
    return {
        'type': 'coneInjection',
        'position': coeffs.get('position', '(0 0 0)'),
        'direction': coeffs.get('direction', '(0 0 1)'),
        'thetaInner': f"constant {coeffs.get('thetaInner', 0)}",
        'thetaOuter': f"constant {coeffs.get('thetaOuter', 30)}",
        'injectionMethod': coeffs.get('injectionMethod', 'disc'),
        'flowType': coeffs.get('flowType', 'constantVelocity'),
        'UMag': coeffs.get('UMag', coeffs.get('injectionSpeed', 1.0)),
        'SOI': coeffs.get('SOI', 0),
        'duration': coeffs.get('duration', 1.0),
        'massTotal': coeffs.get('massTotal', 0),
        'uniformParcelSize': 'nParticle',
        'nParticle': coeffs.get('nParticle', 1),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


def _build_patch_flow_rate_injection(model_name: str, coeffs: dict) -> dict:
    """Write patchFlowRateInjection model dict."""
    return {
        'type': 'patchFlowRateInjection',
        'patch': coeffs.get('patch', coeffs.get('patchName', 'inlet')),
        'U0': coeffs.get('particleVelocity', '(0 0 0)'),
        'SOI': coeffs.get('SOI', 0),
        'duration': coeffs.get('duration', 1.0),
        'uniformParcelSize': 'numberDensity',
        'numberDensity': coeffs.get('numberDensity', 1.0),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


def _build_cell_zone_injection(model_name: str, coeffs: dict) -> dict:
    """Write cellZoneInjection model dict."""
    return {
        'type': 'cellZoneInjection',
        'cellZone': coeffs.get('cellZone', ''),
        'U0': coeffs.get('particleVelocity', '(0 0 0)'),
        'SOI': coeffs.get('SOI', 0),
        'duration': coeffs.get('duration', 1.0),
        'uniformParcelSize': 'numberDensity',
        'numberDensity': coeffs.get('numberDensity', 1.0),
        'volumeFlowRate': coeffs.get('volumeFlowRate', 1e-6),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


def _build_field_activated_injection(model_name: str, coeffs: dict) -> dict:
    """Write fieldActivatedInjection model dict."""
    return {
        'type': 'fieldActivatedInjection',
        'fieldName': coeffs.get('fieldName', 'alpha'),
        'minValue': coeffs.get('minValue', 0.5),
        'U0': coeffs.get('particleVelocity', '(0 0 0)'),
        'SOI': coeffs.get('SOI', 0),
        'duration': coeffs.get('duration', 1.0),
        'volumeFlowRate': coeffs.get('volumeFlowRate', 1e-6),
        'uniformParcelSize': 'nParticle',
        'nParticle': coeffs.get('nParticle', 1),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


def _build_lookup_table_injection(model_name: str, coeffs: dict) -> dict:
    """Write kinematicLookupTableInjection model dict."""
    return {
        'type': 'kinematicLookupTableInjection',
        'inputFile': coeffs.get('inputFile', f'"{model_name}Data"'),
        'SOI': coeffs.get('SOI', 0),
        'uniformParcelSize': 'nParticle',
        'nParticle': coeffs.get('nParticle', 1),
        'sizeDistribution': _build_size_distribution(coeffs),
    }


# Dispatch table — maps OF13 keyword to writer function
_INJECTION_BUILDERS = {
    'manualInjection':              None,   # handled separately (writes positions file)
    'patchInjection':               _build_patch_injection,
    'coneNozzleInjection':          _build_cone_nozzle_injection,
    'coneInjection':                _build_cone_injection,
    'patchFlowRateInjection':       _build_patch_flow_rate_injection,
    'cellZoneInjection':            _build_cell_zone_injection,
    'fieldActivatedInjection':      _build_field_activated_injection,
    'kinematicLookupTableInjection': _build_lookup_table_injection,
}


def _build_injection_models(cloud_data, clouds_dir: str) -> dict:
    """
    Build the full ``injectionModels`` dict.

    The GUI can store injection models in two ways:
    1. Legacy single model: ``lagrangian_models['injectionModel']`` + per-model coeffs
    2. Multi-model dict: ``lagrangian_models['injectionModels']`` = {name: {type, ...}}
    """
    lm = cloud_data.lagrangian_models or {}
    result = {}

    # Multi-model path (preferred)
    if 'injectionModels' in lm and isinstance(lm['injectionModels'], dict):
        for model_name, model_def in lm['injectionModels'].items():
            inj_type = model_def.get('type', 'manualInjection')
            coeffs = dict(model_def)
            if inj_type == 'manualInjection':
                result[model_name] = _build_manual_injection(
                    model_name, coeffs, clouds_dir, cloud_data.name)
            elif inj_type in _INJECTION_BUILDERS:
                builder = _INJECTION_BUILDERS[inj_type]
                result[model_name] = builder(model_name, coeffs)
            else:
                # Unknown / future model — pass through raw
                result[model_name] = coeffs
        return result

    # Legacy single-model path
    inj_model = lm.get('injectionModel', 'manualInjection')
    coeffs = lm.get(inj_model, {}) if inj_model else {}
    if not isinstance(coeffs, dict):
        coeffs = {}

    if inj_model == 'manualInjection' or not inj_model:
        result['model1'] = _build_manual_injection(
            'model1', coeffs, clouds_dir, cloud_data.name)
    elif inj_model in _INJECTION_BUILDERS and _INJECTION_BUILDERS[inj_model] is not None:
        builder = _INJECTION_BUILDERS[inj_model]
        result['model1'] = builder('model1', coeffs)
    else:
        # Unknown — pass through with at minimum a type keyword
        result['model1'] = dict(coeffs)
        result['model1']['type'] = inj_model

    return result


# ─────────────────────────────────────────────────────────────────────────────
# Phase 2 helper — Patch interaction
# ─────────────────────────────────────────────────────────────────────────────

def _build_patch_interaction(lm: dict) -> tuple[str, dict | None]:
    """
    Return ``(modelKeyword, coeffsDict|None)`` for patchInteractionModel.

    Priority:
    1. ``lm['patchInteractionModel']`` — explicit model selector from GUI
    2. ``lm['patchInteraction']`` — per-patch data dict (implies localInteraction)
    3. Default: rebound (backward compat)
    """
    explicit_model = lm.get('patchInteractionModel', '')

    if explicit_model == 'standardWallInteraction':
        sw_coeffs = lm.get('standardWallInteractionCoeffs', {})
        return 'standardWallInteraction', {
            'type': sw_coeffs.get('type', 'rebound'),
            'e': sw_coeffs.get('e', 1.0),
            'mu': sw_coeffs.get('mu', 0.0),
        }
    elif explicit_model == 'rebound':
        rb_coeffs = lm.get('reboundCoeffs', {})
        return 'rebound', {
            'type': 'rebound',
            'UFactor': rb_coeffs.get('UFactor', 0.97),
        }
    elif explicit_model == 'localInteraction' or 'patchInteraction' in lm:
        # Per-patch data: dict mapping patchName -> {type, e, mu}
        per_patch = lm.get('patchInteraction', {})
        patches_list = []
        for patch_name, interaction in per_patch.items():
            patches_list.append(patch_name)
            inter_type = interaction.get('type', 'rebound')
            if inter_type == 'rebound':
                patches_list.append({
                    'type': 'rebound',
                    'e': interaction.get('e', 1.0),
                    'mu': interaction.get('mu', 0.0),
                })
            elif inter_type == 'stick':
                patches_list.append({'type': 'stick'})
            elif inter_type == 'escape':
                patches_list.append({'type': 'escape'})
            else:
                patches_list.append({'type': inter_type})
        return 'localInteraction', {'patches': patches_list}
    else:
        # Default backward-compat: rebound
        return 'rebound', {'type': 'rebound', 'UFactor': 0.97}


# ─────────────────────────────────────────────────────────────────────────────
# Phase 3 helper — Particle forces
# ─────────────────────────────────────────────────────────────────────────────

def _build_particle_forces(lm: dict) -> dict:
    """
    Build ``particleForces`` dict from lagrangian_models.

    Drag forces (enum values from DPMDragForce in model.py):
      sphereDrag, nonSphereDrag, TomiyamaDrag, WenYuDrag,
      ErgunWenYuDrag, GidaspowErgunWenYuDrag, PlessisMasliyahDrag, distortedSphereDrag

    Lift forces:
      SaffmanMeiLiftForce, TomiyamaLift

    Other:
      gravity, pressureGradient, virtualMassForce, BrownianMotion
    """
    forces = {}

    # Drag
    drag = lm.get('dragModel', 'SchillerNaumann')
    _DRAG_MAP = {
        'SchillerNaumann':      ('SchillerNaumannDrag', {}),
        'SchillerNaumannDrag':  ('SchillerNaumannDrag', {}),
        'sphereDrag':           ('sphereDrag', {}),
        'nonSphereDrag':        ('nonSphereDrag', {'phi': lm.get('shapeFactor', 0.9)}),
        'WenYu':                ('WenYuDrag', {}),
        'WenYuDrag':            ('WenYuDrag', {}),
        'ErgunWenYu':           ('ErgunWenYuDrag', {}),
        'ErgunWenYuDrag':       ('ErgunWenYuDrag', {}),
        'GidaspowErgunWenYu':   ('GidaspowErgunWenYuDrag', {}),
        'GidaspowErgunWenYuDrag': ('GidaspowErgunWenYuDrag', {}),
        'PlessisMasliyah':      ('PlessisMasliyahDrag', {}),
        'PlessisMasliyahDrag':  ('PlessisMasliyahDrag', {}),
        'distortedSphereDrag':  ('distortedSphereDrag', {}),
        'TomiyamaDrag':         ('TomiyamaDrag', {
            'sigma': lm.get('dragSurfaceTension', 0.072),
            'contamination': lm.get('contamination', 'pure'),
        }),
    }
    if drag:
        v13_drag, drag_coeffs = _DRAG_MAP.get(drag, (drag, {}))
        forces[v13_drag] = drag_coeffs

    # Lift
    lift = lm.get('liftModel', '')
    if lift and lift != 'none':
        _LIFT_MAP = {
            'SaffmanMei':           'SaffmanMeiLiftForce',
            'SaffmanMeiLiftForce':  'SaffmanMeiLiftForce',
            'TomiyamaLift':         'TomiyamaLift',
        }
        v13_lift = _LIFT_MAP.get(lift, lift)
        lift_coeffs = {}
        if v13_lift == 'TomiyamaLift':
            lift_coeffs = {'sigma': lm.get('liftSurfaceTension', 0.072)}
        forces[v13_lift] = lift_coeffs

    # Gravity
    if lm.get('gravity', True):
        forces['gravity'] = {}

    # Pressure gradient
    if lm.get('pressureGradient', False):
        forces['pressureGradient'] = {}

    # Virtual mass (Phase 3)
    if lm.get('virtualMass', False):
        forces['virtualMassForce'] = {
            'Cvm': lm.get('Cvm', 0.5),
        }

    # Brownian motion (Phase 3)
    if lm.get('brownianMotion', False):
        forces['BrownianMotion'] = {
            'lambda': lm.get('molecularMeanFreePath', 6.8e-8),
            'turbulence': 'true' if lm.get('brownianUseTurbulence', False) else 'false',
            'spherical': 'false',
        }

    # Non-inertial frame (rotating cases)
    if lm.get('nonInertialFrame', False):
        forces['nonInertialFrame'] = {}

    return forces


# ─────────────────────────────────────────────────────────────────────────────
# Phase 4 helpers — Spray sub-models
# ─────────────────────────────────────────────────────────────────────────────

def _build_breakup_model(lm: dict) -> dict | None:
    """
    Return breakup model sub-dict if configured.
    Returns None if no breakup model is set.
    """
    breakup = lm.get('breakupModel', 'none')
    if not breakup or breakup == 'none':
        return None

    _BREAKUP_DEFAULTS = {
        'ReitzKHRT': {
            'B0': 0.61, 'B1': 40.0, 'Ctau': 1.0, 'CRT': 0.1,
            'msLimit': 0.2, 'WeberLimit': 6.0,
        },
        'ReitzDiwakar': {
            'Cbag': 6.0, 'Cb': 0.785, 'Cstrip': 0.5, 'Cs': 10.0,
        },
        'PilchErdman': {
            'B1': 0.375, 'B2': 0.236,
        },
        'TAB': {
            'y0': 0.0, 'yDot0': 0.0, 'Cmu': 10.0, 'Comega': 8.0, 'WeCrit': 12.0,
        },
        'ETAB': {
            'Cmu': 10.0, 'Comega': 8.0, 'WeCrit': 12.0, 'k1': 2.0, 'k2': 0.2,
        },
    }

    coeffs_key = f'{breakup}Coeffs'
    user_coeffs = lm.get(coeffs_key, {})
    default_coeffs = _BREAKUP_DEFAULTS.get(breakup, {})
    merged = {**default_coeffs, **user_coeffs}
    return {breakup: merged}


def _build_atomization_model(lm: dict) -> dict | None:
    """
    Return atomization model sub-dict if configured.
    Returns None if no atomization model is set.
    """
    atom = lm.get('atomizationModel', 'none')
    if not atom or atom == 'none':
        return None

    _ATOM_DEFAULTS = {
        'LISA': {'Cl': 16.0, 'cTau': 1.0, 'Q0': 1.0, 'U0': 0.0},
        'blobsSheetAtomization': {'angle': 60.0},
    }

    coeffs_key = f'{atom}Coeffs'
    user_coeffs = lm.get(coeffs_key, {})
    default_coeffs = _ATOM_DEFAULTS.get(atom, {})
    merged = {**default_coeffs, **user_coeffs}
    return {atom: merged}


def _build_stochastic_collision_model(lm: dict) -> str:
    """Return stochasticCollisionModel keyword (or 'none')."""
    return lm.get('stochasticCollisionModel', 'none')


# ─────────────────────────────────────────────────────────────────────────────
# Phase 5 helpers — Cloud function objects
# ─────────────────────────────────────────────────────────────────────────────

def _build_cloud_functions(lm: dict) -> dict:
    """
    Build the ``cloudFunctions`` sub-dict from lagrangian_models.

    Supported OF13 cloud function keywords (§2.6 of DPM plan):
      particleTracks, particleCollector, particleErosion,
      patchPostProcessing, voidFraction, relativeVelocity, NusseltNumber
    """
    raw_fns = lm.get('cloudFunctions', {})
    if not isinstance(raw_fns, dict):
        return {}

    result = {}
    for fn_name, fn_def in raw_fns.items():
        if not isinstance(fn_def, dict):
            continue
        fn_type = fn_def.get('type', fn_name)

        if fn_type == 'particleTracks':
            result[fn_name] = {
                'type': 'particleTracks',
                'trackInterval': fn_def.get('trackInterval', 5),
                'maxSamples': fn_def.get('maxSamples', 1000000),
                'resetOnWrite': 'yes' if fn_def.get('resetOnWrite', True) else 'no',
            }
        elif fn_type == 'particleCollector':
            patches = fn_def.get('patches', [])
            patches_str = ' '.join(patches) if isinstance(patches, list) else str(patches)
            result[fn_name] = {
                'type': 'particleCollector',
                'patches': f'({patches_str})',
                'surfaceFormat': fn_def.get('surfaceFormat', 'vtk'),
                'resetOnWrite': 'yes' if fn_def.get('resetOnWrite', False) else 'no',
            }
        elif fn_type == 'particleErosion':
            # NOTE: OF13 provides erosion only as a post-processing rate field.
            # Erosion-driven mesh morphing is NOT in OF13 and must NOT be built.
            patches = fn_def.get('patches', [])
            patches_str = ' '.join(patches) if isinstance(patches, list) else str(patches)
            result[fn_name] = {
                'type': 'particleErosion',
                'patches': f'({patches_str})',
                'p': fn_def.get('p', 2.0),
            }
        elif fn_type == 'patchPostProcessing':
            patches = fn_def.get('patches', [])
            patches_str = ' '.join(patches) if isinstance(patches, list) else str(patches)
            result[fn_name] = {
                'type': 'patchPostProcessing',
                'patches': f'({patches_str})',
                'maxStoredParcels': fn_def.get('maxStoredParcels', 100),
            }
        else:
            # Generic: pass through as-is (future models)
            result[fn_name] = dict(fn_def)
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Utility — dict → OpenFOAM format
# ─────────────────────────────────────────────────────────────────────────────

def _dict_to_foam(d, indent=''):
    """Recursively convert a nested dict to OpenFOAM dictionary text."""
    lines = []
    for k, v in d.items():
        if isinstance(v, dict):
            if not v:
                lines.append(f'{indent}{k};')
            else:
                lines.append(f'{indent}{k}')
                lines.append(f'{indent}{{')
                lines.append(_dict_to_foam(v, indent + '    '))
                lines.append(f'{indent}}}')
        elif isinstance(v, list):
            # List of alternating string/dict (used for localInteraction patches)
            lines.append(f'{indent}{k}')
            lines.append(f'{indent}(')
            for item in v:
                if isinstance(item, dict):
                    lines.append(f'{indent}    {{')
                    lines.append(_dict_to_foam(item, indent + '        '))
                    lines.append(f'{indent}    }}')
                else:
                    lines.append(f'{indent}    {item}')
            lines.append(f'{indent});')
        else:
            lines.append(f'{indent}{k} {v};')
    return '\n'.join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Main writer class
# ─────────────────────────────────────────────────────────────────────────────

class LagrangianCaseWriter:
    @staticmethod
    def write_case(case_dir, cloud_data):
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13

        if is_v13:
            LagrangianCaseWriter._write_v13(case_dir, cloud_data)
        else:
            LagrangianCaseWriter._write_legacy(case_dir, cloud_data)

    @staticmethod
    def _write_v13(case_dir, cloud_data):
        """Full v13 case writer implementing plan phases 1-5."""
        os.makedirs(os.path.join(case_dir, 'system'), exist_ok=True)

        # 1. Write fields (0/Lagrangian/...)
        LagrangianFieldsWriter.write(case_dir, cloud_data)

        # 2. Write constant/clouds
        clouds_dir = os.path.join(case_dir, 'constant')
        os.makedirs(clouds_dir, exist_ok=True)
        clouds_path = os.path.join(clouds_dir, 'clouds')
        clouds_content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       wordList;
    location    "constant";
    object      clouds;
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

(
    {cloud_data.name}
);
"""
        with open(clouds_path, 'w', encoding='utf-8') as f:
            f.write(clouds_content)

        # 3. Write constant/<cloudName>Properties
        props_path = os.path.join(clouds_dir, f'{cloud_data.name}Properties')
        lm = cloud_data.lagrangian_models or {}

        # Determine cloud type
        v13_cloud_type = 'cloud'
        if 'packingModel' in lm:
            v13_cloud_type = 'MPPICCloud'
        elif lm.get('collisionModel') == 'particleCollisions':
            v13_cloud_type = 'collidingCloud'

        continuous_phase = cloud_data.carrier_phase if cloud_data.carrier_phase else 'air'
        from foamflow.openfoam.v13.case_spec import CaseSpec
        spec = CaseSpec.from_db()
        is_dense = (spec.dpm_type == 'dense'
                    or spec.solver_module == 'incompressibleDenseParticleFluid')

        # Interpolation schemes
        if is_dense:
            interpolation_schemes = {
                'rho': 'cell',
                f'rho.{continuous_phase}': 'cell',
                'U': 'cellPoint',
                f'U.{continuous_phase}': 'cellPoint',
                'mu': 'cell',
                f'mu.{continuous_phase}': 'cell',
                'alpha': 'cell',
                f'alpha.{continuous_phase}': 'cell',
            }
        else:
            interpolation_schemes = {
                'rho': 'cell',
                'U': 'cellPoint',
                'mu': 'cell',
                'alpha': 'cell',
            }
        if v13_cloud_type != 'MPPICCloud':
            interpolation_schemes.pop('alpha', None)
            interpolation_schemes.pop(f'alpha.{continuous_phase}', None)

        # Solution block
        solution = {
            'active': 'true',
            'coupled': 'true' if cloud_data.coupling_mode == 'twoWayFvModel' else 'false',
            'transient': 'true',
            'cellValueSourceCorrection': ('on' if cloud_data.coupling_mode == 'twoWayFvModel'
                                         else 'off'),
            'maxCo': float(lm.get('maxCo', cloud_data.lagrangian_solution.get('maxCo', 0.3))
                           if cloud_data.lagrangian_solution else 0.3),
            'nCorrectors': int(cloud_data.lagrangian_solution.get('nCorrectors', 1)
                               if cloud_data.lagrangian_solution else 1),
            'sourceTerms': {
                'schemes': {
                    'U': 'semiImplicit 1',
                }
            },
            'interpolationSchemes': interpolation_schemes,
            'integrationSchemes': {
                'U': (cloud_data.lagrangian_schemes.get('U', 'analytical')
                      if cloud_data.lagrangian_schemes else 'analytical'),
            },
        }
        if v13_cloud_type == 'MPPICCloud':
            solution['averagingMethod'] = 'basic'

        # Constant properties
        rho = 1000
        if cloud_data.physical_properties:
            if 'densityModelCoeffs' in cloud_data.physical_properties:
                rho = cloud_data.physical_properties['densityModelCoeffs'].get('rho', 1000)
            elif 'rho' in cloud_data.physical_properties:
                rho = cloud_data.physical_properties['rho']

        constant_properties = {
            'rho0': rho,
            'youngsModulus': float(cloud_data.physical_properties.get('youngsModulus', 1e8)
                                   if cloud_data.physical_properties else 1e8),
            'poissonsRatio': float(cloud_data.physical_properties.get('poissonsRatio', 0.3)
                                   if cloud_data.physical_properties else 0.3),
        }

        # ── Phase 3: Particle forces ──────────────────────────────────────────
        particle_forces = _build_particle_forces(lm)

        # ── Phase 1: Injection models ─────────────────────────────────────────
        injection_models = _build_injection_models(cloud_data, clouds_dir)

        # ── Phase 2: Patch interaction ────────────────────────────────────────
        pi_model, pi_coeffs = _build_patch_interaction(lm)

        # Dispersion model
        dispersion_model = lm.get('dispersionModel', 'none')

        sub_models = {
            'particleForces': particle_forces,
            'injectionModels': injection_models,
            'dispersionModel': dispersion_model,
            'patchInteractionModel': pi_model,
            'stochasticCollisionModel': _build_stochastic_collision_model(lm),
            'surfaceFilmModel': 'none',
        }

        # Attach patch interaction coefficients
        if pi_coeffs:
            sub_models[f'{pi_model}Coeffs'] = pi_coeffs

        # ── Phase 4: Breakup / atomization ────────────────────────────────────
        breakup = _build_breakup_model(lm)
        if breakup:
            sub_models['breakupModel'] = list(breakup.keys())[0]
            sub_models[f'{list(breakup.keys())[0]}Coeffs'] = list(breakup.values())[0]
        else:
            sub_models['breakupModel'] = 'none'

        atomization = _build_atomization_model(lm)
        if atomization:
            sub_models['atomizationModel'] = list(atomization.keys())[0]
            sub_models[f'{list(atomization.keys())[0]}Coeffs'] = list(atomization.values())[0]

        # Heat transfer / phase change (for droplet/reacting clouds)
        heat_transfer = lm.get('heatTransferModel', 'none')
        if heat_transfer and heat_transfer != 'none':
            sub_models['heatTransferModel'] = heat_transfer
            if heat_transfer == 'RanzMarshall':
                sub_models['RanzMarshallCoeffs'] = {
                    'BirdCorrection': lm.get('birdCorrection', 'false'),
                }

        phase_change = lm.get('phaseChangeModel', 'none')
        sub_models['phaseChangeModel'] = phase_change

        devolat = lm.get('devolatilisationModel', 'none')
        sub_models['devolatilisationModel'] = devolat

        surf_rxn = lm.get('surfaceReactionModel', 'none')
        sub_models['surfaceReactionModel'] = surf_rxn

        # Collision models (dense)
        collision = lm.get('collisionModel', 'none')
        if collision == 'particleCollisions':
            sub_models['collisionModel'] = 'pairCollision'
            orig_coeffs = lm.get('particleCollisions', {})
            coeffs = dict(orig_coeffs)
            if coeffs.get('pairModel') == 'linearSpringDashpot':
                rest_rest = (orig_coeffs.get('linearSpringDashpotCoeffs', {})
                             .get('restRestitution', 0.9))
                fric_coeff = (orig_coeffs.get('linearSpringDashpotCoeffs', {})
                              .get('frictionCoeff', 0.1))
                coeffs['pairModel'] = 'pairSpringSliderDashpot'
                coeffs['maxInteractionDistance'] = 0.0025
                coeffs['writeReferredParticleCloud'] = 'no'
                coeffs['pairSpringSliderDashpotCoeffs'] = {
                    'useEquivalentSize': 'no',
                    'alpha': rest_rest,
                    'b': 1.5,
                    'mu': fric_coeff,
                    'cohesionEnergyDensity': 0.0,
                    'volumeFactor': 1.0,
                    'collisionResolutionSteps': 12,
                }
                coeffs['wallModel'] = 'wallSpringSliderDashpot'
                coeffs['wallSpringSliderDashpotCoeffs'] = {
                    'useEquivalentSize': 'no',
                    'collisionResolutionSteps': 12,
                    'youngsModulus': 1e8,
                    'poissonsRatio': 0.23,
                    'alpha': rest_rest,
                    'b': 1.5,
                    'mu': fric_coeff,
                    'cohesionEnergyDensity': 0.0,
                }
                coeffs.pop('linearSpringDashpotCoeffs', None)
            if is_dense:
                coeffs['U'] = f'U.{continuous_phase}'
            sub_models['pairCollisionCoeffs'] = coeffs
        elif collision != 'none':
            sub_models['collisionModel'] = collision

        for key in ('packingModel', 'dampingModel'):
            if key in lm:
                sub_models[key] = lm[key]

        # MPPIC extras
        if v13_cloud_type == 'MPPICCloud':
            alphaPacked = float(cloud_data.physical_properties.get('alphaPacked', 0.6)
                                if cloud_data.physical_properties else 0.6)
            pSolid = float(cloud_data.physical_properties.get('pSolid', 10.0)
                           if cloud_data.physical_properties else 10.0)
            beta = float(cloud_data.physical_properties.get('beta', 2.0)
                         if cloud_data.physical_properties else 2.0)
            eps = float(cloud_data.physical_properties.get('eps', 1e-7)
                        if cloud_data.physical_properties else 1e-7)
            e_coeff = float(cloud_data.physical_properties.get('e', 0.9)
                            if cloud_data.physical_properties else 0.9)
            sub_models['particleStressModel'] = {
                'type': 'HarrisCrighton',
                'alphaPacked': alphaPacked,
                'pSolid': pSolid,
                'beta': beta,
                'eps': eps,
            }
            sub_models['correctionLimitingMethod'] = {'type': 'none'}
            sub_models['timeScaleModel'] = {
                'type': 'isotropic',
                'alphaPacked': alphaPacked,
                'e': e_coeff,
            }
            sub_models['isotropyModel'] = 'stochastic'
            sub_models['stochasticCoeffs'] = {
                'timeScaleModel': {
                    'type': 'isotropic',
                    'alphaPacked': alphaPacked,
                    'e': e_coeff,
                }
            }
            if sub_models.get('dampingModel') == 'relaxation':
                sub_models['relaxationCoeffs'] = {
                    'timeScaleModel': {
                        'type': 'nonEquilibrium',
                        'alphaPacked': alphaPacked,
                        'e': e_coeff,
                    }
                }
            sub_models['stochasticCollisionModel'] = 'none'

        # ── Phase 5: Cloud functions ──────────────────────────────────────────
        cloud_fns = _build_cloud_functions(lm)

        # Build file
        body_solution = _dict_to_foam(solution, '    ')
        body_constant = _dict_to_foam(constant_properties, '    ')
        body_submodels = _dict_to_foam(sub_models, '    ')
        body_cloudfns = _dict_to_foam(cloud_fns, '    ') if cloud_fns else ''

        cloud_fns_section = ''
        if cloud_fns:
            cloud_fns_section = f"""
cloudFunctions
{{
{body_cloudfns}
}}"""

        props_content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant";
    object      {cloud_data.name}Properties;
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

type            {v13_cloud_type};

solution
{{
{body_solution}
}}

constantProperties
{{
{body_constant}
}}

subModels
{{
{body_submodels}
}}{cloud_fns_section}
"""
        with open(props_path, 'w', encoding='utf-8') as f:
            f.write(props_content)

        # 4. Coupling
        if cloud_data.coupling_mode == 'twoWayFvModel':
            LagrangianCloudFvModelWriter.write(case_dir, cloud_data)
        elif cloud_data.coupling_mode == 'oneWayFunctionObject':
            LagrangianCloudFunctionWriter.write(case_dir, cloud_data)

    @staticmethod
    def _write_legacy(case_dir, cloud_data):
        """Pre-v13 legacy writer (unchanged)."""
        LagrangianFieldsWriter.write(case_dir, cloud_data)
        LagrangianPhysicalPropertiesWriter.write(case_dir, cloud_data)
        LagrangianModelsWriter.write(case_dir, cloud_data)
        LagrangianSchemesWriter.write(case_dir, cloud_data)
        LagrangianSolutionWriter.write(case_dir, cloud_data)

        if cloud_data.coupling_mode == 'twoWayFvModel':
            LagrangianCloudFvModelWriter.write(case_dir, cloud_data)
        elif cloud_data.coupling_mode == 'oneWayFunctionObject':
            LagrangianCloudFunctionWriter.write(case_dir, cloud_data)
