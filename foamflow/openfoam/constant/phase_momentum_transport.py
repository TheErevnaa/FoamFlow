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
    if key == 'Stokes' and StressModelDB.hasNonNewtonianTransport(mid):
        key = 'generalisedNewtonian'  # FA-RL1-18: the transport specification is the stored law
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
        _extend_laminar(laminar, mid, entry)
        _refuse_nonpositive_lambda(laminar, entry.openfoam_type)  # FA-A26-2
        return {'laminar': laminar}

    if entry.openfoam_type == 'generalisedNewtonian':
        # FA-RL1-18: the law and its coefficients are the material's transport
        # specification (one stored place, the same block the single-phase writer
        # writes); a constant law is v13's Newtonian sub-model
        # (generalisedNewtonian.C:58-63, strainRateViscosityModels/*/*.C read()).
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.openfoam.constant.momentum_transport import generalised_newtonian_laminar
        block = generalised_newtonian_laminar(CoreDBReader(), MaterialDB.getXPath(mid))
        return {'laminar': block or {'model': 'generalisedNewtonian', 'viscosityModel': 'Newtonian'}}

    # thixotropic / other flat-coefficient models
    for name, info in entry.coefficients.items():
        laminar[name] = info.get('default')
    _extend_laminar(laminar, mid, entry)
    return {'laminar': laminar}


def _extend_laminar(laminar: dict, mid: str, entry) -> None:
    """MOD-001/002/012, MA-025 for every caller (single-phase and per-phase VoF):
    PTT epsilon, multi-mode `modes`, lambdaThixotropic residualAlpha / sigmay.
    All additions are absent at their defaults."""
    from foamflow.openfoam.v13.single_phase_stress import _extend_flat
    model = laminar.pop('model')
    _extend_flat(laminar, mid, entry)
    laminar_items = dict(laminar)
    laminar.clear()
    laminar['model'] = model
    laminar.update(laminar_items)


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
        # MA-016: a Newtonian phase may carry its own RAS/LES model (the ones
        # phaseIncompressible registers); a phase with a viscoelastic or
        # generalised-Newtonian stress model stays laminar.
        from foamflow.coredb.stress_model_db import StressModelDB
        key = StressModelDB.effectivePhaseTurbulence(self._mid)
        if key in StressModelDB.PHASE_RAS_MODELS:
            self._data = {'simulationType': 'RAS',
                          'RAS': {'model': key, 'turbulence': 'on'}}
            return self
        if key in StressModelDB.PHASE_LES_MODELS:
            from foamflow.openfoam.constant.momentum_transport_phase import MomentumTransportPhase
            self._data = MomentumTransportPhase(
                self._rname, self._phase_name, self._mid)._phaseLESBlock(key)
            return self
        self._data = {'simulationType': 'laminar'}
        if StressModelDB.perPhaseTransportLaw(self._mid) is not None:
            # RV-MAT-6: the phase's viscosity law as v13 generalisedNewtonian
            # (laminar { model generalisedNewtonian; viscosityModel <law>; <law>Coeffs }),
            # the same block the single-phase writer emits.
            from foamflow.coredb.coredb_reader import CoreDBReader
            from foamflow.openfoam.constant.momentum_transport import MomentumTransport
            shim = MomentumTransport.__new__(MomentumTransport)
            shim._rname, shim._lawMid, shim._db, shim._data = self._rname, self._mid, CoreDBReader(), {}
            shim._constructLaminarProperties()
            self._data.update(shim._data)
            return self
        self._data.update(build_stress_model_data(self._mid))
        return self


def _refuse_nonpositive_lambda(laminar: dict, model: str) -> None:
    """FA-A26-2: Maxwell.C:98 and :367 divide by lambda (Giesekus and PTT derive
    from Maxwell), so a relaxation time <= 0 gives inf or a stop."""
    lams = [m.get('lambda') for m in laminar.get('modes') or []] or [laminar.get('lambda')]
    for lam in lams:
        try:
            ok = float(str(lam).strip()) > 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise ValueError(f'{model} stress model: the relaxation time lambda is {lam!r}; OpenFOAM 13 '
                             'divides by it (Maxwell.C:98, :367). Enter a relaxation time greater than '
                             '0 s on the material dialog.')
