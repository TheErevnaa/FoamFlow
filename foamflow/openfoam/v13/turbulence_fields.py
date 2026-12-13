# -*- coding: utf-8 -*-
"""
Turbulence field routing for OpenFOAM v13.

This module maps turbulence model names to the required field names and
boundary condition classes.  Foundation OpenFOAM-13 uses the kinematic
turbulent viscosity field 'nut' for BOTH incompressible and compressible
families (the legacy dynamic 'mut' field / mutkWallFunction was removed in
OpenFOAM 3.0 and does not exist in v13).

Additional fields for full v13 canonical coverage:
  - kt      : kkLOmega laminar kinetic energy
  - km      : mixtureKEpsilon mixture k (Euler-Euler)
  - epsilonm: mixtureKEpsilon mixture epsilon (Euler-Euler)
  - B       : Reynolds-stress tensor (channel/DNS flows)
"""

from typing import List, Any
from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry

# Import all boundary condition classes
from foamflow.openfoam.boundary_conditions.k import K
from foamflow.openfoam.boundary_conditions.epsilon import Epsilon
from foamflow.openfoam.boundary_conditions.omega import Omega
from foamflow.openfoam.boundary_conditions.nut import Nut
from foamflow.openfoam.boundary_conditions.nuTilda import NuTilda
from foamflow.openfoam.boundary_conditions.gamma_int import GammaInt
from foamflow.openfoam.boundary_conditions.re_thetat import ReThetat
from foamflow.openfoam.boundary_conditions.alphat import Alphat
from foamflow.openfoam.boundary_conditions.R import R
from foamflow.openfoam.boundary_conditions.v2 import V2
from foamflow.openfoam.boundary_conditions.f import F
from foamflow.openfoam.boundary_conditions.q import Q
from foamflow.openfoam.boundary_conditions.kl import Kl
from foamflow.openfoam.boundary_conditions.dynamic_lagrangian_fields import Flm, Fmm

# New P2 fields
from foamflow.openfoam.boundary_conditions.transport_fields import (
    Kt,
)
from foamflow.openfoam.boundary_conditions.euler_fields import (
    EulerMixtureK, EulerMixtureEpsilon,
)

# ─────────────────────────────────────────────────────────────────────────────
# MODEL → FIELD NAMES MAP (using the generic 'nut' placeholder)
# The actual viscosity field (nut vs mut) is resolved at build time based on
# whether the solver family is compressible.
# ─────────────────────────────────────────────────────────────────────────────
MODEL_FIELDS_MAP = {
    'laminar': [],
    'kEpsilon': ['k', 'epsilon', 'nut'],
    'RNGkEpsilon': ['k', 'epsilon', 'nut'],
    'realizableKE': ['k', 'epsilon', 'nut'],
    'LaunderSharmaKE': ['k', 'epsilon', 'nut'],
    'kEpsilonLopesdaCosta': ['k', 'epsilon', 'nut'],  # MOD-030
    'buoyantKEpsilon': ['k', 'epsilon', 'nut'],
    'LaheyKEpsilon': ['k', 'epsilon', 'nut'],
    'mixtureKEpsilon': ['k', 'epsilon', 'nut'],
    'kOmega': ['k', 'omega', 'nut'],
    'kOmega2006': ['k', 'omega', 'nut'],
    # MOD-004..007: incompressible-only RAS k-epsilon variants
    # (src/MomentumTransportModels/incompressible/RAS/*: k and epsilon MUST_READ)
    'LienCubicKE': ['k', 'epsilon', 'nut'],
    'ShihQuadraticKE': ['k', 'epsilon', 'nut'],
    'LamBremhorstKE': ['k', 'epsilon', 'nut'],
    'LienLeschziner': ['k', 'epsilon', 'nut'],
    'kOmegaSST': ['k', 'omega', 'nut'],
    'kOmegaSSTSAS': ['k', 'omega', 'nut'],
    'kOmegaSSTLM': ['k', 'omega', 'gammaInt', 'ReThetat', 'nut'],
    # R2-fix C (LWB-009): multiphaseEuler phase models. kOmegaSSTSato is a
    # kOmegaSST (v13 src/MomentumTransportModels/phaseCompressible/RAS/
    # kOmegaSSTSato/kOmegaSSTSato.H: class kOmegaSSTSato : public kOmegaSST),
    # continuousGasKEpsilon a kEpsilon (continuousGasKEpsilon.H). Without the
    # rows the registry fallback returned no k/omega/nut and the solver
    # stopped on "cannot find 0/omega.water".
    'kOmegaSSTSato': ['k', 'omega', 'nut'],
    'continuousGasKEpsilon': ['k', 'epsilon', 'nut'],
    # GG-432: NicenoKEqn / continuousGasKEqn derive from kEqn, SmagorinskyZhang
    # from Smagorinsky (src/MomentumTransportModels/phaseCompressible/LES/).
    'NicenoKEqn': ['k', 'nut'],
    'continuousGasKEqn': ['k', 'nut'],
    'SmagorinskyZhang': ['nut'],
    'SpalartAllmaras': ['nuTilda', 'nut'],
    'LRR': ['k', 'epsilon', 'R', 'nut'],
    'SSG': ['k', 'epsilon', 'R', 'nut'],
    'v2f': ['k', 'epsilon', 'v2', 'f', 'nut'],
    'kkLOmega': ['k', 'kl', 'kt', 'omega', 'nut'],  # kt added
    'Smagorinsky': ['nut'],
    'WALE': ['nut'],
    'kEqn': ['k', 'nut'],
    'dynamicKEqn': ['k', 'nut'],
    # MOD-008: ReynoldsStress LES model, MUST_READ R (ReynoldsStress.C:149)
    'DeardorffDiffStress': ['R', 'nut'],
    # MOD-008: dynamicLagrangian.C:84-103, MUST_READ flm and fmm
    'dynamicLagrangian': ['flm', 'fmm', 'nut'],
    'kOmegaSSTDES': ['k', 'omega', 'nut'],
    'SpalartAllmarasDES': ['nuTilda', 'nut'],
    'SpalartAllmarasDDES': ['nuTilda', 'nut'],
    'SpalartAllmarasIDDES': ['nuTilda', 'nut'],
}

# ─────────────────────────────────────────────────────────────────────────────
# FIELD → CLASS MAP (incompressible; 'nut' used here)
# ─────────────────────────────────────────────────────────────────────────────
FIELD_CLASS_MAP_INCOMPRESSIBLE = {
    'k': K,
    'epsilon': Epsilon,
    'omega': Omega,
    'nuTilda': NuTilda,
    'gammaInt': GammaInt,
    'ReThetat': ReThetat,
    'nut': Nut,
    'alphat': Alphat,
    'R': R,
    'v2': V2,
    'f': F,
    'q': Q,
    'kl': Kl,
    'kt': Kt,
    'flm': Flm,
    'fmm': Fmm,
}

# Compressible: 'nut' stays (Foundation-13 has no 'mut'); SA reads the kinematic 'nuTilda'
# too (FA-RG4-6, SpalartAllmaras.C:191-201)
FIELD_CLASS_MAP_COMPRESSIBLE = {
    **FIELD_CLASS_MAP_INCOMPRESSIBLE,
}

# Euler mixture turbulence fields (not phase-qualified)
EULER_MIXTURE_FIELD_CLASS_MAP = {
    'mixtureKEpsilon': {
        'km': EulerMixtureK,
        'epsilonm': EulerMixtureEpsilon,
    }
}


def get_turbulence_fields(model_key: str, energy_on: bool = False,
                          compressible: bool = False) -> List[str]:
    """Retrieve the names of required turbulence fields for a given model.

    Parameters
    ----------
    model_key : str
        Turbulence model key (e.g. 'kOmegaSST', 'SpalartAllmaras').
    energy_on : bool
        If True, appends 'alphat'.
    compressible : bool
        Accepted for the callers; OpenFOAM 13 uses the same field names (nut,
        nuTilda) for compressible flow.
    """
    if model_key in MODEL_FIELDS_MAP:
        fields = list(MODEL_FIELDS_MAP[model_key])
    else:
        fields = TurbulenceRegistry.instance().get_required_fields(model_key, energy_on=False)

    if model_key != 'laminar' and energy_on:
        if 'alphat' not in fields:
            fields.append('alphat')

    return fields


def get_field_class(field_name: str, compressible: bool = False) -> Any:
    """Retrieve the boundary condition class for a field name."""
    if compressible:
        return FIELD_CLASS_MAP_COMPRESSIBLE.get(field_name)
    return FIELD_CLASS_MAP_INCOMPRESSIBLE.get(field_name)


def get_adapter_turbulence_fields(spec: Any, region: str) -> List[str]:
    """Returns required turbulence field names for an adapter."""
    compressible = getattr(spec, 'compressible', False)
    fields = get_turbulence_fields(
        spec.turbulence_model,
        energy_on=getattr(spec, 'energy_on', False),
        compressible=compressible,
    )
    return fields


def get_adapter_turbulence_field_objects(spec: Any, reg_prop: Any,
                                         time: str,
                                         processor_no: Any = None) -> List[Any]:
    """Returns boundary condition field instances for an adapter."""
    compressible = getattr(spec, 'compressible', False)
    active_names = get_turbulence_fields(
        spec.turbulence_model,
        energy_on=getattr(spec, 'energy_on', False),
        compressible=compressible,
    )
    fields = []
    for name in active_names:
        cls = get_field_class(name, compressible=compressible)
        if cls:
            fields.append(cls(reg_prop, time, processor_no))
    return fields


def _phaseUngated():
    from foamflow.openfoam.boundary_conditions.phase_turbulence_fields import (PhaseEpsilon, PhaseK,
                                                                               PhaseOmega)
    return {'k': PhaseK, 'epsilon': PhaseEpsilon, 'omega': PhaseOmega}


def get_model_turbulence_field_objects(model_key: str, spec: Any, reg_prop: Any,
                                       time: str,
                                       processor_no: Any = None) -> List[Any]:
    """Field objects for an explicit model (a multiphaseEuler phase whose
    momentumTransport.<phase> names its own model, LWB-026)."""
    compressible = getattr(spec, 'compressible', False)
    _PHASE_UNGATED = _phaseUngated()
    fields = []
    for name in get_turbulence_fields(model_key,
                                      energy_on=getattr(spec, 'energy_on', False),
                                      compressible=compressible):
        # FA-RC2-20: the phase's own model decides; the single-phase writers
        # gate k/epsilon/omega on the REGION model (omega.py build0), so a
        # kOmegaSST phase under a kEpsilon region lost its omega.<phase>.
        cls = _PHASE_UNGATED.get(name) or get_field_class(name, compressible=compressible)
        if cls:
            fields.append(cls(reg_prop, time, processor_no))
    return fields


def get_euler_mixture_turbulence_field_objects(spec: Any, reg_prop: Any,
                                               time: str,
                                               processor_no: Any = None) -> List[Any]:
    """Return Euler mixture turbulence field objects (km, epsilonm) if applicable.

    These are NOT phase-qualified; they are mixture-level fields.
    """
    model_key = getattr(spec, 'turbulence_model', '')
    mixture_map = EULER_MIXTURE_FIELD_CLASS_MAP.get(model_key, {})
    fields = []
    for field_name, cls in mixture_map.items():
        fields.append(cls(reg_prop, time, processor_no))
    return fields
