# -*- coding: utf-8 -*-
"""Which turbulence-registry family the active v13 solver MODULE links.

LWB-048 / LWB-014 / LWB-125 / GG-381. Only multiphaseEuler resolves per-phase
(phaseCompressible) models, where the "multiphase" registry family belongs
(phaseCompressibleMomentumTransportModels.C:66-83 makes kEpsilon, RNGkEpsilon,
kOmegaSST, Smagorinsky, kEqn plus the Euler-only mixtureKEpsilon/LaheyKEpsilon).
The VoF and drift-flux modules solve ONE mixture momentum equation and link the
single-phase libraries (v13 applications/modules/incompressibleVoF/Make/options:
-lincompressibleMomentumTransportModels; compressibleVoF and
incompressibleDriftFlux: -lcompressibleMomentumTransportModels), so
mixtureKEpsilon / LaheyKEpsilon are "Unknown RASModel type" there and kOmegaSST /
LES were hidden. Fix agent B adds turbulence_families.builds() for the same
check; the integration merge may route this through it.

S1-4 (2026-11-18): moved here from foamflow/view/setup/models/
turbulence_module_family.py, which re-exports it, so that models.turbulence.get
and the Turbulence dialog read the same rule without the command importing the
view.
"""

from foamflow.coredb.models_db import ModelsDB, MultiphaseModel


def moduleSolverFamily(family: str) -> str:
    if family == 'incompressible' and _isDenseParticleFluid():
        # FA-A26-4: incompressibleDenseParticleFluid.H:139 builds
        # phaseIncompressible::momentumTransportModel, whose table
        # (phaseIncompressibleMomentumTransportModels.C:66-80) holds only
        # kEpsilon, kOmegaSST, Smagorinsky and kEqn beside laminar.
        return 'phaseIncompressible'
    if family != 'multiphase':
        return family
    try:
        from foamflow.coredb.region_db import RegionDB; model = RegionDB.getMultiphaseModel((RegionDB.multiphaseRegions() or [''])[0])
    except Exception:
        return family
    if model == MultiphaseModel.VOLUME_OF_FLUID:
        return 'incompressible'
    if model in (MultiphaseModel.COMPRESSIBLE_VOF, MultiphaseModel.DRIFT_FLUX):
        return 'compressible'
    return family


# FA-RG-1: the incompressible momentum-transport table (LienCubicKE, ShihQuadraticKE,
# LamBremhorstKE, LienLeschziner, kkLOmega, kEpsilonLopesdaCosta, ...) is linked only into
# these OpenFOAM 13 modules (applications/modules/<module>/Make/options:
# -lincompressibleMomentumTransportModels; incompressibleFluid through fluidSolver).  Every
# other module links the compressible table, whatever the flow-type flag says.
INCOMPRESSIBLE_TABLE_MODULES = frozenset((
    'incompressibleFluid', 'incompressibleVoF', 'incompressibleMultiphaseVoF',
    'incompressibleDenseParticleFluid'))

_moduleSolverFamily_before_table = moduleSolverFamily


def moduleSolverFamily(family: str) -> str:
    family = _moduleSolverFamily_before_table(family)
    if family != 'incompressible':
        return family
    try:
        from foamflow.openfoam.solver import findSolver
        module = getattr(findSolver(), 'solver_module', '') or ''
    except Exception:
        return family
    if module and module not in INCOMPRESSIBLE_TABLE_MODULES:
        return 'compressible'
    if module in PHASE_INCOMPRESSIBLE_TABLE_MODULES:
        return 'phaseIncompressible'
    return family


# RV-MAT-2: incompressibleDenseParticleFluid builds phaseIncompressible::momentumTransportModel
# (applications/modules/incompressibleDenseParticleFluid/incompressibleDenseParticleFluid.C:203);
# that table holds laminar, kEpsilon, kOmegaSST, Smagorinsky and kEqn only
# (src/MomentumTransportModels/phaseIncompressible/phaseIncompressibleMomentumTransportModels.C:40-80).
PHASE_INCOMPRESSIBLE_TABLE_MODULES = frozenset(('incompressibleDenseParticleFluid',))


def _isDenseParticleFluid() -> bool:
    from foamflow.openfoam.v13.turbulence_families import is_dense_particle_fluid
    return is_dense_particle_fluid()
