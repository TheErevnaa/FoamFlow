# -*- coding: utf-8 -*-
from typing import Optional
from foamflow.openfoam.v13.adapters.base import SolverFamilyAdapter
from foamflow.openfoam.v13.adapters.incompressible_fluid import IncompressibleFluidAdapter
from foamflow.openfoam.v13.adapters.fluid import FluidAdapter
from foamflow.openfoam.v13.adapters.shock_fluid import ShockFluidAdapter
from foamflow.openfoam.v13.adapters.isothermal_fluid import IsothermalFluidAdapter
from foamflow.openfoam.v13.adapters.vof import VOFAdapter
from foamflow.openfoam.v13.adapters.drift_flux import DriftFluxAdapter
from foamflow.openfoam.v13.adapters.multiphase_euler import MultiphaseEulerAdapter
from foamflow.openfoam.v13.adapters.solid import SolidAdapter
from foamflow.openfoam.v13.adapters.solid_displacement import SolidDisplacementAdapter
from foamflow.openfoam.v13.adapters.film import FilmAdapter
from foamflow.openfoam.v13.adapters.multicomponent_fluid import MulticomponentFluidAdapter
from foamflow.openfoam.v13.adapters.xi_fluid import XiFluidAdapter
from foamflow.openfoam.v13.adapters.single_phase_energy import SinglePhaseEnergyAdapter
from foamflow.openfoam.v13.adapters.dense_particle_fluid import DenseParticleFluidAdapter
from foamflow.openfoam.v13.adapters.conjugate_heat_transfer import ConjugateHeatTransferAdapter

_ADAPTERS = {
    "incompressible_single_phase": IncompressibleFluidAdapter(),
    "compressible_single_phase": FluidAdapter(),
    "density_based_compressible": ShockFluidAdapter(),
    "compressible_isothermal_single_phase": IsothermalFluidAdapter(),
    "single_phase_with_energy": SinglePhaseEnergyAdapter(),
    "vof_two_phase": VOFAdapter("vof_two_phase"),
    "vof_cavitation": VOFAdapter("vof_cavitation"),
    "vof_multiphase": VOFAdapter("vof_multiphase"),
    "compressible_vof": VOFAdapter("compressible_vof"),
    "compressible_multiphase_vof": VOFAdapter("compressible_multiphase_vof"),
    "drift_flux": DriftFluxAdapter(),
    "euler_euler": MultiphaseEulerAdapter(),
    "solid": SolidAdapter(),
    "solid_displacement": SolidDisplacementAdapter(),
    "isothermal_film_standalone": FilmAdapter("isothermal_film_standalone"),
    "isothermal_film_coupled": ConjugateHeatTransferAdapter(),
    "dpm_inert": MulticomponentFluidAdapter("dpm_inert"),
    "dpm_droplet": MulticomponentFluidAdapter("dpm_droplet"),
    "dpm_combusting": MulticomponentFluidAdapter("dpm_combusting"),
    "dpm_dense_colliding": DenseParticleFluidAdapter("dpm_dense_colliding"),
    "dpm_dense_mppic": DenseParticleFluidAdapter("dpm_dense_mppic"),
    "premixed_combustion": XiFluidAdapter(),
    "reacting_multicomponent_combustion": MulticomponentFluidAdapter("reacting_multicomponent_combustion"),
    "conjugate_heat_transfer": ConjugateHeatTransferAdapter()
}

def get_adapter(family_key: str) -> Optional[SolverFamilyAdapter]:
    return _ADAPTERS.get(family_key)
