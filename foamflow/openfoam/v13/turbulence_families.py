# -*- coding: utf-8 -*-
"""Multiphase sub-families of the v13 turbulence registry (LWB-048).

The coarse 'multiphase' solver family (feature_availability.solver_family)
covers solvers with different v13 run-time selection tables:

- incompressibleVoF builds incompressible::momentumTransportModel (every
  single-phase incompressible model);
- compressibleVoF and incompressibleDriftFlux build
  compressible::momentumTransportModel (incompressibleDriftFlux.H:109), which
  adds buoyantKEpsilon;
- multiphaseEuler builds the phase models:
  phaseCompressibleMomentumTransportModels.C:66-83 (kEpsilon, RNGkEpsilon,
  kOmegaSST, Smagorinsky, kEqn) plus
  multiphaseEuler/momentumTransportModels/momentumTransportModels.C:31-49
  (LaheyKEpsilon, kOmegaSSTSato, continuousGasKEpsilon, mixtureKEpsilon, ...).

LaheyKEpsilon / mixtureKEpsilon written for incompressibleVoF abort foamRun
with "Unknown RASModel type" (RASModel.C:121).

Registry entries carry the coarse tag 'multiphase' when ANY multiphase solver
builds them, plus the sub-family tags below that say which.
"""
from __future__ import annotations

from typing import Iterable, Optional

SUBFAMILY_TAGS = ('multiphaseVoF', 'multiphaseCompressible', 'multiphaseEuler')

MULTIPHASE_SUBFAMILIES = {
    'volumeOfFluid': ('multiphaseVoF',),
    'compressibleVoF': ('multiphaseVoF', 'multiphaseCompressible'),
    'driftFlux': ('multiphaseVoF', 'multiphaseCompressible'),
    'eulerEuler': ('multiphaseEuler',),
}


def active_multiphase_model(rname: Optional[str] = None) -> Optional[str]:
    """MRMP / FF-0841: the multiphase model of region ``rname``. Without a region: the sole region's model in
    a single-region case; in a multi-region case the one model every multiphase region shares ('off' when no
    region is multiphase), or None (unknown: every sub-family accepted) when the regions differ."""
    try:
        from foamflow.coredb.region_db import RegionDB
        if rname is not None:
            return RegionDB.getMultiphaseModel(rname).value
        from foamflow.coredb.coredb_reader import CoreDBReader
        regions = CoreDBReader().getRegions()
        models = {RegionDB.getMultiphaseModel(r).value for r in regions}
        if len(regions) <= 1:
            return models.pop() if models else 'off'
        models.discard('off')
        if not models:
            return 'off'
        return models.pop() if len(models) == 1 else None
    except Exception:
        return None


def accepted_subfamilies(multiphase_model: Optional[str]) -> tuple:
    """Sub-family tags the given multiphase model builds; all when unknown."""
    return MULTIPHASE_SUBFAMILIES.get(multiphase_model or '', SUBFAMILY_TAGS)


def builds(model_entry, multiphase_model: Optional[str]) -> bool:
    """True when the multiphase solver *multiphase_model* constructs the model."""
    tags = set(model_entry.solver_families)
    if 'multiphase' not in tags:
        return False
    own = tags.intersection(SUBFAMILY_TAGS)
    if not own:          # generic multiphase entry (laminar)
        return True
    return bool(own.intersection(accepted_subfamilies(multiphase_model)))


def narrow_to_active_multiphase(models: list, solver_family: Optional[str],
                                multiphase_model: Optional[str] = None) -> list:
    """Narrow a 'multiphase'-filtered model list to the active solver's table."""
    if solver_family != 'multiphase':
        return models
    if multiphase_model is None:
        multiphase_model = active_multiphase_model()
    return [m for m in models if builds(m, multiphase_model)]


def is_dense_particle_fluid() -> bool:
    """FA-A26-4: True when the active solver module is
    incompressibleDenseParticleFluid, which builds
    phaseIncompressible::momentumTransportModel (incompressibleDenseParticleFluid.H:139)."""
    try:
        from foamflow.openfoam.solver import findSolver
        solver = findSolver()
    except Exception:
        return False
    return getattr(solver, 'solver_module', None) == 'incompressibleDenseParticleFluid'
