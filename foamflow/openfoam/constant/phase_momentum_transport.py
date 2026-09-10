# -*- coding: utf-8 -*-
"""Per-phase momentum-transport writers for VoF ``twoPhaseTransport``.

When a VoF region uses per-phase momentum transport:
  - constant/momentumTransport (mixture)   -> ``simulationType twoPhaseTransport;``
  - constant/momentumTransport.<phase>      -> that phase's laminar stress model
    (Newtonian / generalised-Newtonian / viscoelastic Maxwell|Giesekus / thixotropic),
    driven by the phase material's ``stressModel`` and the stress-model registry.

The same ``build_stress_model_data`` helper is reused by the single-phase
laminar momentum-transport writer so viscoelastic flow also works single-phase.
"""
from __future__ import annotations

from foamflow.coredb.stress_model_db import StressModelDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


def build_stress_model_data(mid: str) -> dict:
    """Return the ``laminar { ... }`` model block for a material's stress model,
    or ``{}`` for a plain Newtonian (Stokes) phase (which needs no model block).
    """
    registry = StressModelRegistry.instance()
    key = StressModelDB.getModel(mid)
    entry = registry.get(key)
    if entry is None or entry.openfoam_type == 'Stokes':
        return {}

    laminar: dict = {'model': entry.openfoam_type}

    if entry.family == 'viscoelastic':
        coeffs = StressModelDB.getViscoelasticCoeffs(mid)
        laminar['nuM'] = coeffs['nuM']
        laminar['lambda'] = coeffs['lambda']
        if entry.openfoam_type == 'Giesekus':
            laminar['alphaG'] = coeffs['alphaG']
        return {'laminar': laminar}

    if entry.openfoam_type == 'generalisedNewtonian':
        vm_key = StressModelDB.getViscosityModel(mid)
        vm = entry.viscosity_models.get(vm_key, {})
        laminar['viscosityModel'] = vm.get('openfoam_type', vm_key)
        coeff_block = {n: info.get('default') for n, info in vm.get('coefficients', {}).items()}
        if coeff_block:
            laminar[f"{laminar['viscosityModel']}Coeffs"] = coeff_block
        return {'laminar': laminar}

    # thixotropic / other flat-coefficient models
    for name, info in entry.coefficients.items():
        laminar[name] = info.get('default')
    return {'laminar': laminar}


class MixtureMomentumTransport(DictionaryFile):
    """constant/momentumTransport for a VoF region using per-phase transport."""

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'momentumTransport')
        self._rname = rname

    def build(self):
        if self._data is not None:
            return self
        self._data = {'simulationType': 'twoPhaseTransport'}
        return self


class PhaseMomentumTransport(DictionaryFile):
    """constant/momentumTransport.<phase> for a single VoF phase."""

    def __init__(self, rname: str, phase_name: str, mid: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname),
                         f'momentumTransport.{phase_name}')
        self._rname = rname
        self._phase_name = phase_name
        self._mid = mid

    def build(self):
        if self._data is not None:
            return self
        # Per-phase stress models are laminar (RAS/LES per phase is not exposed
        # yet — OF13 supports it, but the GUI selector is laminar-only for now).
        self._data = {'simulationType': 'laminar'}
        self._data.update(build_stress_model_data(self._mid))
        return self
