#!/usr/bin/env python
# -*- coding: utf-8 -*-
import logging; from foamflow.openfoam.generation_report import writer_fault
from copy import deepcopy

from foamflow.coredb.region_db import RegionDB
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.numerical_db import NumericalDB, PressureVelocityCouplingScheme
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB, RadiationModel, FilmModel
from foamflow.coredb.reference_values_db import ReferenceValuesDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.solver import is_density_based, is_structural_solid
from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.fv_solution_writers import V13FvSolutionWriter

logger = logging.getLogger(__name__)

# Marks a source-block entry the case never chose. The writers drop it rather
# than emit a key, which is not the same as emitting a default: a dictionary
# key that is present states an engineering choice, and OpenFOAM's own default
# applies when it is absent.
_SENTINEL_UNSET = None

# Linear-solver iteration caps.
#
# The writer used to hardcode `maxIter 5` on EVERY solver. That is not a
# conservative choice: OpenFOAM does not merely truncate at the cap, it ACCEPTS
# whatever the solve has reached, so a diverging solve is handed to the outer
# loop as though it had converged. externalCoupledCavity showed it plainly --
# "Solving for h, Initial residual = 1, Final residual = 4.72, No Iterations 5"
# -- and the run then FPE'd inside omegaWallFunction once k/omega went bad.
# The same cap also blocked the transonic package on squareBend and starves
# verticalChannelLTS, whose tutorial asks for 20 on the fields and 50 on p.
#
# Empirically, across the 299 fvSolution files shipped with OpenFOAM 13 only
# TWO use `maxIter 5`; 37 use 20, 20 use 50, 23 use 100, and most ship no cap
# at all (OpenFOAM's own default is 1000). 20 is the modal value for field
# solves, and pressure -- the stiffest equation -- is consistently given more.
# Raising a cap can only let a solve converge further; it cannot make a
# converged solve worse. A user-set maxIter still overrides both.
#
# 2026-07-28: the writer now emits NO cap, so OpenFOAM's own default of 1000
# (lduMatrix.C:38) applies and the RESIDUAL terminates every solve.
#
# The reasoning that pushed 5 -> 20/50 also rules out 20/50 as the endpoint. A
# cap does not truncate a solve, it ACCEPTS it: the loop is
#   while (nIterations < maxIter && !checkConvergence(tolerance, relTol))
# and reaching the cap exits silently -- the only extra message any OpenFOAM
# solver prints is "solution singularity" (SolverPerformance.C:116). A capped
# solve is therefore indistinguishable in the log from a converged one.
#
# That matters more now than it did. Until this change `relTol 0.1` ended 88% of
# transient solves in one sweep, so the cap almost never bound. With relTol 0 on
# the final correctors (below), `tolerance` and `maxIter` become the only
# stopping criteria -- a binding cap would silently become the usual way a solve
# ends, which would make the certification programme's own convergence
# measurement circular.
#
# The failsafe is not lost: OpenFOAM's 1000 still stops a runaway, and cap
# binding is now reported by the transient convergence analyser rather than
# accepted. A user-set maxIter from LinearSolversDialog still wins.
MAX_ITER_FIELD = None
MAX_ITER_PRESSURE = None

# Reachable absolute tolerances. The writer used to emit `tolerance 1e-16`,
# which no solve can ever meet, so `relTol`/`maxIter` always decided. That was
# survivable while relTol was 0.1 and stopped everything after one sweep; it is
# not survivable once the final corrector runs at relTol 0, because then the
# absolute tolerance is what has to end the solve. These are the values the
# OpenFOAM 13 tutorials use.
TOLERANCE_PRESSURE = '1e-6'
TOLERANCE_FIELD = '1e-5'


def _final_corrector(config, overrides=None):
    """The `<field>Final` twin of a solver entry.

    OpenFOAM consults `<field>Final` on the LAST corrector of a time step, and
    every tutorial writes it as `pFinal { $p; relTol 0; }` -- same solver, same
    preconditioner, but the relative tolerance dropped so the step actually
    converges before time advances.

    The writer used to assign the `*Final` key the SAME dict object as its base
    entry, so `relTol 0.1` was inherited verbatim and the final corrector stopped
    one decade below where the step started. That put a floor under every time
    step's residual, which is why `residualControl` was unreachable and PIMPLE
    burned all its outer correctors on 141 of 153 transient cases.

    Only the top-level relTol changes; a GAMG preconditioner's own relTol is a
    separate inner control and is preserved, exactly as `$p` inheritance does.

    `overrides` carries anything the user authored under the group's
    `final` block. `$p_rgh; relTol 0;` is the common tutorial form, but not the
    only one: sloshingTank2D solves p_rgh on GAMG and p_rghFinal on PCG with its
    own tolerance and maxIter, which inheritance-plus-relTol cannot express. An
    override for `solver` also drops the base entry's `preconditioner`/`smoother`
    unless the user restated them -- a preconditioner is only valid for the
    solver it was chosen for (PCG's DIC is rejected outright by PBiCGStab).
    """
    if not isinstance(config, dict) or config.get('solver') == 'diagonal':
        return config
    final = deepcopy(config)
    final['relTol'] = '0'
    if overrides:
        if overrides.get('solver') and overrides['solver'] != final.get('solver'):
            final.pop('preconditioner', None)
            final.pop('smoother', None)
        _update_final(final, overrides)  # GG-985/129/234/407/408/414: GAMG extras nest
    return final


def _at_schema_default(value, default) -> bool:
    """True when a CoreDB value still equals its schema default.

    Writers carry stabilising overrides for stiff solver families. Those must
    apply only to untouched settings: once a user (or a tutorial plan) authors
    a value explicitly, the GUI is the source of truth.
    """
    try:
        return float(value) == float(default)
    except (TypeError, ValueError):
        return str(value).strip() == str(default).strip()


class FvSolution(DictionaryFile):
    def __init__(self, rname: str = None):
        """

        Args:
            rname: Region name. None for global fvSolution of multi region case, empty string for single region.
        """
        super().__init__(FileSystem.caseRoot(), self.systemLocation('' if rname is None else rname), 'fvSolution')

        self._rname = rname
        self._writer = DictWriter.for_backend(V13FvSolutionWriter)

        self._db = CoreDBReader()

        self._region = None
        self._species = None

        if rname is not None:
            self._region = self._db.getRegionProperties(rname)
            self._species = MaterialDB.getSpecies(RegionDB.getMaterial(rname))

    _FINAL_OVERRIDE_KEYS = ('solver', 'preconditioner', 'smoother',
                            'tolerance', 'relTol', 'maxIter', 'preconditionerTolerance', 'nPreSweeps', 'nVcycles')

    def _solutionControl(self, name: str):
        """A tri-state PIMPLE/SIMPLE switch: 'yes', 'no', or None for unstated.

        None means the writer emits nothing and OpenFOAM's own default applies,
        which is what most tutorials do -- 18 of the 33 incompressibleVoF
        fvSolution files say nothing about correctPhi, while 9 say yes and 6 say
        no. Emitting a default either way would state something the case never
        asked for.
        """
        try:
            value = self._db.getValue(
                f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/solutionControls/{name}")
        except (LookupError, ValueError, TypeError, AttributeError):
            return None
        return value if value in ('yes', 'no') else None

    def _finalOverrides(self, group_name: str, fallback_group: str = None) -> dict:
        """User-authored `<field>Final` settings for a linear-solver group.

        Empty for almost every case -- the derived `$base; relTol 0;` form is
        what the tutorials use. It exists for the ones where the final corrector
        is a genuinely different solve (sloshingTank2D: GAMG for p_rgh, PCG for
        p_rghFinal with its own tolerance and maxIter).
        """
        out = {}
        for group in (group_name, fallback_group):
            if not group:
                continue
            xpath = (f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}"
                     f"/linearSolvers/{group}/final")
            for key in self._FINAL_OVERRIDE_KEYS:
                try:
                    value = self._db.getValue(f"{xpath}/{key}")
                except LookupError:
                    continue
                if value not in (None, '') and key not in out:
                    out[key] = value
            if out:
                break
        return out

    def _read_solver_config(self, group_name: str, default_config: dict,
                            fallback_group: str = None) -> dict:
        xpath = f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/{group_name}"
        try:
            solver = self._db.getValue(f"{xpath}/solver")
        except LookupError:
            solver = None
        if not solver and fallback_group:
            # The GUI exposes ONE "Pressure" linear-solver section, stored under
            # linearSolvers/p. A buoyant case solves p_rgh instead, and reading
            # only the p_rgh group meant the authored pressure solver was
            # silently ignored and the built-in GAMG-preconditioned default won
            # (hotRoom: authored PCG/DIC, emitted PCG/{GAMG,DIC}).
            xpath = (f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}"
                     f"/linearSolvers/{fallback_group}")
            try:
                solver = self._db.getValue(f"{xpath}/solver")
            except LookupError:
                solver = None
        if not solver:
            return default_config

        if solver == 'diagonal':
            return {'solver': solver}

        config = deepcopy(default_config)
        config['solver'] = solver
        if solver not in _PRECONDITIONED_SOLVERS:  # WB-114: only Krylov solvers read it
            config.pop('preconditioner', None)
        
        for field in ('tolerance', 'relTol', 'minIter', 'maxIter', 'smoother',
                      'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'):
            try:
                val = self._db.getValue(f"{xpath}/{field}")
                if val:
                    config[field] = _asymmetric_safe(group_name, field, val); _with_agglomeration_levels(config)
            except LookupError:
                pass
                
        try:
            precond = self._db.getValue(f"{xpath}/preconditioner")
        except LookupError:
            precond = None
        if precond:
            if precond == 'GAMG':
                precond_dict = {'preconditioner': 'GAMG', 'smoother': _default_gamg_smoother(default_config)}
                for field in ('preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol'):
                    try:
                        val = self._db.getValue(f"{xpath}/{field}")
                        if val:
                            dict_key = field.replace('preconditioner', '').lower()
                            if dict_key == 'smoother':
                                precond_dict['smoother'] = _asymmetric_safe(group_name, 'smoother', val)
                            elif dict_key == 'tolerance':
                                precond_dict['tolerance'] = val
                            elif dict_key == 'reltol':
                                precond_dict['relTol'] = val
                    except LookupError:
                        pass
                config['preconditioner'] = precond_dict
            else:
                config['preconditioner'] = _asymmetric_safe(group_name, 'preconditioner', precond)
        _with_sweep_counts(config, self._db, xpath)  # GG-041/044/128/413/415/418/419
        return config

    def build(self):
        if self._data is not None:
            return self

        # Check if this is the thin film region
        film_params = ModelsDB.getFilmParams()
        is_film = self._rname is not None and ModelsDB.isFilmRegion(self._rname, film_params)  # WB-242 (M): standalone film
        if is_film:
            self._generateFilmSolution()
            return self

        if self._region is None:
            # Global fvSolution in multi region case
            self._data = self._writer.build_global_multi_region(self._db)
            return self

        if is_density_based():
            self._constructShockFluidSolution()
            return self

        if is_structural_solid(self._rname):  # FF-0769: the region's module in a multi-region case
            self._constructStructuralSolution()
            return self

        underRelaxaitionFactorsXPath = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/underRelaxationFactors'

        # If region name is empty string, the only fvSolution in single region case.
        # Otherwise, fvSolution of specified region.
        scheme = self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/pressureVelocityCouplingScheme')
        consistent = 'no'
        momentumPredictor = 'on'
        energyOn = ModelsDB.isEnergyModelOn()

        if scheme == PressureVelocityCouplingScheme.SIMPLEC.value and self._region.isFluid():
            consistent = 'yes'

        # A high-speed compressible STEADY run needs the whole coupled control
        # package the transonic tutorials ship, not just 'transonic yes'. The
        # settings constrain one another and none of them works alone:
        #     transonic yes   -> p matrix becomes ASYMMETRIC, which in turn
        #                        forces the asymmetric p solver picked in
        #                        _constructSolversP() (PCG is rejected outright)
        #     consistent yes  -> SIMPLEC, which is only stable with p relaxed at 1
        #     h relaxation<=0.9 -> an UNRELAXED energy equation drives the
        #                        temperature negative within ~8 iterations
        #                        ("Negative initial temperature T0", squareBend)
        # Bisection on squareBend (Mach 0.99) showed system/fvSolution to be the
        # sole cause of its stall, and every partial subset of these settings
        # still failed. Ticking "High-speed compressible flow" is an explicit
        # opt-in to this regime, so it selects the package as a unit. Explicit
        # user relaxation overrides are applied later and still win.
        # Pressure-based 'fluid' only. Density-based shockFluid also reports
        # transonic (it is built for supersonic flow), but SIMPLEC and pressure
        # under-relaxation are pressure-correction concepts that mean nothing
        # to a Kurganov central-upwind scheme -- applying them there would be
        # actively wrong.
        highSpeedFluid = False
        if self._region.isFluid():
            try:
                from foamflow.openfoam.solver import findSolver
                _cmd = findSolver(self._rname)
                highSpeedFluid = (_cmd is not None
                                  and _cmd.solver_module == 'fluid'
                                  and self._isTransonic())
            except Exception as exc:
                writer_fault('fv_solution.build', exc); logger.debug('high-speed package probe failed; keeping standard '
                             'pressure-velocity settings', exc_info=True)
        # SIMPLEC and pressure under-relaxation are steady pressure-correction
        # concepts. The pressure-matrix conditioning below is not, and a
        # transient transonic run needs it just as badly: nacaAirfoil takes the
        # identical SIGFPE inside GAMGSolver::solveCoarsestLevel without it.
        highSpeedSteady = highSpeedFluid and not GeneralDB.isTimeTransient()
        if highSpeedSteady:
            consistent = 'yes'

        # A solidificationMelting region with gravity (p_rgh) diverges with SIMPLE, one corrector and the
        # momentum predictor on (planning/pcm/03_GRAVITY.md s5): SIMPLEC is selected for it.
        try:
            from foamflow.coredb.solidification_db import pcm_requires_simplec
            if self._region.isFluid() and pcm_requires_simplec(self._db, self._rname):
                consistent = 'yes'
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('PCM coupling probe failed; keeping the standard settings', exc_info=True)

        if not NumericalDB.useMomentumPredictor(self._db, self._rname):  # FF-1117b: absent = the module's v13 default
            momentumPredictor = 'off'

        from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
        scalarFields = [name for _, name in written_scalars(self._db)]
        if len(scalarFields) > 0:
            scalarFieldNames = '|' + '|'.join(scalarFields)
        else:
            scalarFieldNames = ''

        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13

        # No maxIter here either, for the same reason as the field solvers: the
        # phase-fraction solve was stopping on the cap rather than on its
        # tolerance in 10.5% of solves across the transient suite (1082 of
        # 10339), and OpenFOAM accepts a capped solve silently. The VoF
        # tutorials set nAlphaSubCycles/MULESCorr and leave the sweep count to
        # the residual.
        alpha_config = self._read_solver_config('alpha', {
            'solver': 'smoothSolver',
            'smoother': 'symGaussSeidel',
            'tolerance': '1e-8',
            'relTol': 0,
            # no minIter: v13 default 0 (lduMatrixSolver.C:161)
        })
        alpha_solvers = {
            'nAlphaCorr':
                self._db.getValue(_mpx(self._rname) + '/numberOfCorrectors'),
            'nAlphaSubCycles':
                self._db.getValue(
                    _mpx(self._rname) + '/maxIterationsPerTimeStep'),
            **self._getMULESSettings(),
            'nLimiterIter':
                self._db.getValue(_mpx(self._rname) + '/numberOfMulesIterations'),
            **_previous_correction_entry(self),  # alphaApplyPrevCorr: twoPhaseSolver.C:65-66
            **alpha_config  # b109: the matrix kind is judged on the written block
        }
        if 'MULES' in alpha_solvers:  # nIter carried in MULES (MULES.C:59-61)
            alpha_solvers.pop('nLimiterIter', None)
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        cmd = cmd and findSolver(self._rname); is_two_phase_vof = (cmd and cmd.solver_module in ('incompressibleVoF', 'compressibleVoF'))  # noqa: E702 - MRMP: the region's module
        # FA-RG3-8: multiphaseVoFSolver.C:66-90 reads neither key.
        if cmd and getattr(cmd, 'solver_module', None) in (
                'incompressibleMultiphaseVoF', 'compressibleMultiphaseVoF'):
            alpha_solvers.pop('nAlphaCorr', None)
            alpha_solvers.pop('MULESCorr', None)
        # compressibleVoF solves a temperature equation directly, so its
        # fvSolution needs a `T` linear-solver entry (the tutorials carry
        # "(T|k|B|nuTilda)"). The old `T`-in-regex guard keyed on
        # `self._region is None`, which never holds here (that path returns
        # early at build() top), so `T` was never emitted → the solver fatals
        # "keyword T is undefined". Emit T for the compressible VoF families.
        needs_temperature_solver = bool(
            cmd and cmd.solver_module in ('compressibleVoF', 'compressibleMultiphaseVoF'))
        # FF-0078. FSDomega is a solved scalar and was in neither the plain nor
        # the Final group, so v13 stopped with "keyword FSDomegaFinal is
        # undefined in .../system/fvSolution/solvers". It is gated the same way
        # the field itself is -- when FSD is the selected combustion model --
        # and resolved through the registry the writer emits with rather than
        # against a hard-coded type name, which is the FF-0076 fault.
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        from foamflow.openfoam.v13.combustion_registry import (
            emitted_combustion_type)
        needs_fsd_solver = emitted_combustion_type(
            CombustionModelDB.getCombustionModel().value) == 'FSD'
        if not is_v13 or not is_two_phase_vof:
            alpha_solvers['cAlpha'] = self._db.getValue(
                _mpx(self._rname) + '/phaseInterfaceCompressionFactor')
            if not is_v13:
                alpha_solvers['icAlpha'] = 0

        is_dense_dpm = (cmd and cmd.solver_module in ('incompressibleDenseParticleFluid', 'compressibleDenseParticleFluid'))
        cname = "air"
        if is_dense_dpm:
            from foamflow.base.model.DPM_model import DPMModelManager
            props = DPMModelManager.properties()
            if props.enabled and props.clouds:
                cname = props.clouds[0].carrier_phase

        solvers = {}
        if is_dense_dpm:
            # The cloud's volume-fraction solve has its OWN group: cyclone and
            # column both give "cloud:alpha.*" a GAMG entry, and reusing the
            # generic alpha config emitted smoothSolver/1e-8/relTol 0 against a
            # reference asking for GAMG/1e-06/0.1. Falls back to the alpha
            # config so a project that never touched the new group is unchanged.
            _cloud_cfg = self._read_solver_config('cloudAlpha', alpha_config)
            _cloud_blocks = _cloud_alpha_solvers({**alpha_solvers, **_cloud_cfg}, self)
            solvers.update(_cloud_blocks)
            # FA-RE-013: the Implicit packing alphaEqn.solve() reads <name>Final
            # on the final iteration (fvMatrixSolve.C:315-326); the later
            # pattern wins (dictionary.C:376), so the authored Final follows.
            _cloud_final = self._finalOverrides('cloudAlpha')
            if _cloud_final:
                for _key, _block in _cloud_blocks.items():
                    if isinstance(_block, dict) and _key.endswith('"'):
                        solvers[_key[:-1] + 'Final"'] = _final_corrector(_block, _cloud_final)
            solvers[f'alpha.{cname}'] = {
                'max': _dense_carrier_max(self)
            }
        else:
            solvers['"alpha.*"'] = alpha_solvers

        # NUM-D4 (user 15 Nov): the strict phase-fraction set is the default of
        # every multiphaseEuler case without a stationary phase, MRF or not
        # (mixerVessel2DMRF has an MRF zone and none of that set).
        _mp_strict_alpha = False

        # Momentum (U/turbulence) solver default. multiphaseEuler uses
        # smoothSolver/symGaussSeidel (matching the tutorials): PBiCGStab+DILU
        # computes a reciprocal diagonal (calcReciprocalD) that FPEs on the
        # near-singular phase-momentum matrix when a phase fraction -> 0 (e.g. a
        # bubble column / fluidised bed full of the other phase).
        _momentum_default = {
            'solver': 'PBiCGStab',
            'preconditioner': 'DILU',
            'tolerance': TOLERANCE_FIELD,
            'relTol': '0.1',
            # no minIter: v13 default 0 (lduMatrixSolver.C:161)
        }
        _is_mp_euler = False
        _euler_smooth = {
            'solver': 'smoothSolver',
            'smoother': 'symGaussSeidel',
            'tolerance': '1e-7',
            'relTol': '0.1',
            # no minIter: v13 default 0 (lduMatrixSolver.C:161)
        }
        try:
            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            if is_multiphase_euler(rname=self._rname):
                _is_mp_euler = True
                _momentum_default = dict(_euler_smooth)
                # FF-0068. ONE name per pair, carrying the authored value: v13
                # takes the first of {nCorrectors, nAlphaCorr} it finds, and
                # nAlphaSubCycles before nSubCycles (phaseSystem.C:417-431).
                # Writing both names let a hardcoded `nCorrectors 1` discard
                # the user's count. The shipped 1 / 2 are the bed tutorial's.
                alpha_solvers['nCorrectors'] = alpha_solvers.pop('nAlphaCorr')
                alpha_solvers.setdefault('nAlphaSubCycles', 2)
                _mp_strict_alpha = not stationary_phase_drops_mules(self._region.rname)
                if _mp_strict_alpha:
                    # NUM-D4 / FA-A24-3: aeratedStirredTankMRF's values fill only
                    # what the user left untouched; authored settings stand.
                    # phaseSystem.C:415-440 reads them for every phase system.
                    alpha_solvers.update({
                        'nCorrectors': _mp_count(self._db, _NCORR, '1', 3, self._rname),
                        'nAlphaSubCycles': _mp_count(self._db, _NSUB, '1', 3, self._rname),  # foamflow.cfg.xml default 1
                    })
                    if 'MULES' not in alpha_solvers:
                        alpha_solvers.pop('nLimiterIter', None)
                        alpha_solvers['MULES'] = {
                            'nIter': _mp_count(self._db, _NMULES, '3', 1, self._rname),
                            'globalBounds': 'yes'}
                    alpha_solvers.setdefault('MULESCorrRelax', 0.5)
                    if not _solver_group_authored(self._db, 'alpha'):
                        alpha_solvers['tolerance'] = '1e-10'
                # A stationary phase (packed bed) uses the tutorial-exact
                # minimal alpha dict: the VoF MULES controls interact badly
                # with the moving-phase rescaling around a static bed.
                try:
                    from foamflow.coredb.coredb import CoreDB as _CDB
                    from foamflow.coredb.region_db import RegionDB as _RDB
                    _db2 = _CDB()
                    _xp = (_RDB.getXPath(self._region.rname)
                           + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties')
                    if _stationary_phase_present(_db2, _xp, self._region.rname):  # b116
                        for _k in ('MULESCorr', 'nLimiterIter', 'alphaApplyPrevCorr',
                                   'cAlpha'):  # FF-0068
                            alpha_solvers.pop(_k, None)
                except Exception as exc:
                    writer_fault('fv_solution.build', exc, dropped=True); logger.debug('stationary-phase alpha strip skipped', exc_info=True)
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('multiphase-Euler probe failed; keeping standard momentum solver defaults', exc_info=True)

        _with_function1_sub_cycles(alpha_solvers, self._db, self._rname)  # GG-103/168/238
        _alpha_block_safe(solvers.get('"alpha.*"'), self); solvers.update({
                '"cellDisplacement.*"': self._read_solver_config('cellDisplacement', {
                    'solver': 'GAMG',
                    'tolerance': '1e-5',
                    'relTol': '0',
                    'smoother': 'GaussSeidel',
                    'cacheAgglomeration': 'true',
                    'nCellsInCoarsestLevel': '10',
                    'agglomerator': 'faceAreaPair',
                    'mergeLevels': '1',
                }),
                # Route through linearSolvers overrides (2026-06-12, Test 9:
                # forwardStep needs smoothSolver/symGaussSeidel for p) — the
                # 'p' and 'energy' groups previously bypassed
                # /numericalConditions/linearSolvers entirely.
                'p': (p := self._read_solver_config('p', self._constructSolversP())),
                'pFinal': _final_corrector(p, self._finalOverrides('p')),
                # pcorr (flux correction after mesh motion / a topology change) has its OWN
                # group, never p's: v13 looks up solvers.subDict("pcorr") (solution.C:355), a
                # fatal error when absent (dictionary.C:853-859) and only solved when correctPhi
                # (default mesh.dynamic(), fluidSolver.C:63-67) or the topology changes. Every
                # tutorial that solves it states "pcorr.*" with a loose tolerance and relTol 0;
                # none shares p's entry. It is always a Laplacian, plus ddt(psi) when
                # compressible (CorrectPhi.C:98-105,170-177): symmetric even where p is
                # transonic. The default is the dialog's (linear_solver_rules.py 'pcorr').
                #
                'pcorr': (pcorr := self._read_solver_config('pcorr', {
                    'solver': 'PCG',
                    'preconditioner': 'DIC',
                    'tolerance': '0.001',
                    'relTol': '0',
                })),
                'pcorrFinal': _final_corrector(pcorr, self._finalOverrides('pcorr')),
                'p_rgh': (p_rgh := self._read_solver_config('p_rgh', {
                    'solver': 'PCG',
                    'preconditioner': {
                        'preconditioner': 'GAMG',
                        'smoother': 'DIC',
                        'tolerance': '1e-5',
                        'relTol': '0.1',
                    },
                    'tolerance': TOLERANCE_PRESSURE,
                    'relTol': '0.1',
                    # no minIter: v13 default 0 (lduMatrixSolver.C:161)
                }, fallback_group='p')),
                'p_rghFinal': _final_corrector(p_rgh, self._finalOverrides('p_rgh', fallback_group='p')),
                r'"h(|\..*)"': (h := self._read_solver_config('energy', dict(_euler_smooth) if _is_mp_euler else self._constructSolversH())),
                r'"h(|\..*)Final"': _final_corrector(h, self._finalOverrides('energy')),
                r'"e(|\..*)"': h,
                r'"e(|\..*)Final"': _final_corrector(h, self._finalOverrides('energy')),
                # rho: PCG/DIC is symmetric-only and fatals "Unknown asymmetric
                # matrix solver PCG" for compressible cases where the density
                # equation is a transport (asymmetric) matrix — forwardStep,
                # prism, and the transonic `fluid` tutorials. PBiCGStab/DILU is
                # the general asymmetric-capable solver that also solves the
                # symmetric case correctly, so it works across the whole family.
                'rho': (rho := self._read_solver_config('rho', {
                    'solver': 'PBiCGStab',
                    'preconditioner': 'DILU',
                    'tolerance': TOLERANCE_FIELD,
                    'relTol': '0.1',
                    # no minIter: v13 default 0 (lduMatrixSolver.C:161)
                })),
                'rhoFinal': _final_corrector(rho, self._finalOverrides('rho')),
                # cellMotionU*: the mesh-motion Laplacian is a SYMMETRIC matrix,
                # so the momentum group's PBiCGStab/DILU is rejected with
                # "Unknown symmetric matrix preconditioner DILU". movingCone's
                # fvSolution uses PCG/DIC — mirror it.
                r'"cellMotionU.*"': self._read_solver_config('cellMotion', {
                    'solver': 'PCG',
                    'preconditioner': 'DIC',
                    'tolerance': '1e-08',
                    'relTol': '0',
                }),
                # km/epsilonm: the MIXTURE k-epsilon model (multiphaseEuler
                # bubbleColumn) solves undotted mixture fields the `(|\..*)`
                # phase-suffix cannot match — list them explicitly.
                # R: the Reynolds-stress closures (LRR/SSG) solve the stress
                # tensor itself — ductSecondaryFlow's fvSolution is "(U|k|epsilon|R)".
                # (cellMotionU* has its own symmetric PCG/DIC entry above.)
                # Either fatals with "keyword <field> is undefined in
                # .../solvers" when the field is written but has no entry.
                rf'"(U|R|{"T|" if needs_temperature_solver else ""}k|km|kl|kt|epsilon|epsilonm|omega|nuTilda|v2|f|sigma|scalar|Yi|gammaInt|ReThetat|ha|hau|b|Xi|ft|fu|egr|{"FSDomega|" if needs_fsd_solver else ""}kappai|kappa[0-9]+|Theta{scalarFieldNames})(|\..*)"': (others := self._read_solver_config('momentum', dict(_momentum_default))),
                rf'"(U|R|{"T|" if needs_temperature_solver else ""}k|km|kl|kt|epsilon|epsilonm|omega|nuTilda|v2|f|sigma|scalar|Yi|gammaInt|ReThetat|ha|hau|b|Xi|ft|fu|egr|{"FSDomega|" if needs_fsd_solver else ""}kappai|kappa[0-9]+|Theta{scalarFieldNames})(|\..*)Final"': _final_corrector(others, self._finalOverrides('momentum')),
                # `age` now has its own linear-solver group; it falls back to the
                # momentum settings only when that group is empty, which is how
                # it always behaved. The tutorials do tune it separately —
                # hotRoomComfort and roomResidenceTime both run age at
                # relTol 0.001 against a momentum group at 0.1 — and there was
                # no way to say so.
                'age': self._read_solver_config('age', self._read_solver_config(
                    'momentum', {
                        'solver': 'PBiCGStab',
                        'preconditioner': 'DILU',
                        'tolerance': TOLERANCE_FIELD,
                        'relTol': '0.1',
                        # no minIter: v13 default 0 (lduMatrixSolver.C:161)
                    })),
            })

        # Hydrostatic pressure field: when hydrostaticInitialisation is active
        # the solver adds a ph_rgh field that needs its own linear-solver entry,
        # else "keyword ph_rgh is undefined in dictionary fvSolution/solvers"
        # (smallPoolFire2D). Reuse the p_rgh solver config (matches the
        # tutorial).
        #
        # FF-0097. This asked whether the pressure MODE was ph_rgh. The field is
        # required by the prghTotalHydrostaticPressure BOUNDARY CONDITION, which
        # p.py emits on the strength of the outlet's prghForm and never consults
        # the mode -- so a p_rgh case with total-hydrostatic outlets got the BC
        # and none of its support. `hydrostaticPressureRequired` is the one
        # predicate all three supply sites now share. It is read through
        # `self._db`, the object this file is being written from, rather than
        # through a fresh CoreDB() inside the except.
        try:
            from foamflow.openfoam.v13.hydrostatic_pressure import (
                hydrostaticPressureRequired)
            if hydrostaticPressureRequired(self._db, self._rname):
                solvers['ph_rgh'] = p_rgh
                solvers['ph_rghFinal'] = _final_corrector(p_rgh, self._finalOverrides('p_rgh', fallback_group='p'))
        except (LookupError, ValueError, TypeError, AttributeError, NameError):
            pass

        # Add radiation solver entries
        if __import__('foamflow.openfoam.v13.solved_equations', fromlist=['x']).radiation_active(self._db, self._rname):  # T8-S2 D8: G only where the radiation fvModel runs
            rad_model = ModelsDB.getRadiationModel()
            if rad_model == RadiationModel.P1:
                # "G.*" (not exact "G") so the PIMPLE final-corrector field GFinal
                # is covered too — else the solver aborts "keyword GFinal is undefined".
                solvers['"G.*"'] = self._read_solver_config('radiation', {
                    'solver': 'GAMG',
                    'smoother': 'GaussSeidel',
                    'tolerance': '1e-6',
                    'relTol': '0.01',
                })
            elif rad_model == RadiationModel.FVDOM:
                # OF13 fvDOM discrete-ordinate intensity fields are named `Ii`
                # (v8 used `ILambda`); match both so the solver finds `Ii`.
                solvers['"(Ii|ILambda).*"'] = self._read_solver_config('radiation', {
                    'solver': 'PBiCGStab',
                    'preconditioner': 'DILU',
                    'tolerance': '1e-4',
                    'relTol': '0',
                })
            # FA-RA-9: the user's linearSolvers/radiation/final overrides are
            # the `<name>Final` entry, read on the final PIMPLE iteration
            # (fvMatrixSolve.C:278-342: P1.C:235 solves G, radiativeIntensityRay.C:272
            # solves "Ii"). An exact key wins over the regex entry above.
            radFinal = self._finalOverrides('radiation')
            if radFinal and rad_model in (RadiationModel.P1, RadiationModel.FVDOM):
                base, name = (('"G.*"', 'GFinal') if rad_model == RadiationModel.P1
                              else ('"(Ii|ILambda).*"', 'IiFinal'))
                solvers[name] = _final_corrector(solvers[base], radFinal)
            # FA-RA-10: viewFactor writes no solver entry. OpenFOAM 13 solves
            # its radiosity system directly with LUsolve (viewFactor.C:557),
            # not through an fvMatrix, so no `qr` entry is ever read.
        
        # High-speed package: also drop the minimum-iteration floor.
        # The matching maxIter strip that used to live here is now unconditional
        # -- the writer emits no cap for any case, so there is nothing left to
        # lift. The transonic tutorials ship neither key.
        if highSpeedFluid:
            for _name, _cfg in solvers.items():
                if not isinstance(_cfg, dict):
                    continue
                if str(_cfg.get('minIter', '')) == '1':
                    _cfg.pop('minIter')

        # Check if dynamic mesh is active by checking the database or checking if dynamicMeshDict exists.
        has_dynamic_mesh = False
        try:
            from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService; from foamflow.openfoam.system.remesh_pimple import remesh_stitch_switches
            rname = self._rname or ''
            has_dynamic_mesh = DynamicMeshService().hasMotionForRegion(rname)
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('dynamic-mesh service probe failed; assuming static mesh', exc_info=True)

        if not has_dynamic_mesh:
            try:
                from foamflow.openfoam.file_system import FileSystem
                has_dynamic_mesh = (FileSystem.constantPath(self._rname or '') / 'dynamicMeshDict').is_file()
            except Exception as exc:
                writer_fault('fv_solution.build', exc); logger.debug('dynamicMeshDict presence check failed; assuming static mesh', exc_info=True)

        if not has_dynamic_mesh:
            # FF-0956 (GW.7 AC): no product writer reads the tutorial corpus' gui_input_plan.json any more
            # (it scanned declared_substitutions / steps area 'dynamicMesh' of a file beside the case). The
            # project's own model answers instead: the dynamicMeshDict this region's writer builds from
            # CoreDB (mover, topology changer, zones generator, mesh sequence, distributor, remesh) is not
            # empty. v13 reads correctMeshPhi with lookup (no default) where a moving mesh stitches its
            # non-conformal couplings (moving_fvMeshStitcher.C:1068-1072), so the key follows the moving
            # mesh the case actually writes, never a test plan. See _dynamic_mesh_dict_from_model (tail).
            try:
                has_dynamic_mesh = _dynamic_mesh_dict_from_model(self._rname)
            except Exception as exc:
                writer_fault('fv_solution.build', exc)
                logger.debug('model dynamic-mesh probe failed; assuming static mesh', exc_info=True)
            # The constantPath/dynamicMeshDict presence check above stays: it reads the case
            # being written, not the corpus. Line count kept (FF-H712: cited lines below).
            # Behaviour change only for a case whose plan named a dynamic mesh the model does not
            # hold: such a case writes no dynamicMeshDict, so v13 builds a static fvMesh and never
            # reads correctMeshPhi; stating it there was a test-corpus artefact. Cases whose model
            # has a moving mesh are unchanged.

        SIMPLE = {
                'consistent': consistent,
                'momentumPredictor': momentumPredictor,
                # STEADY cases need this as much as transient ones. Omitting it
                # here while _constructSolversP() keys the symmetric/asymmetric
                # choice off _isTransonic() left the two inconsistent: the p
                # solver picked DILU for an asymmetric matrix that the missing
                # key never made asymmetric ("Unknown symmetric matrix
                # preconditioner DILU", squareBend).
                'transonic': 'yes' if self._transonicPressure() else 'no',
                'nNonOrthogonalCorrectors':
                    self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfNonOrthogonalCorrectors'),
                # only for fluid
                # 'pRefPoint': self._db.getVector(
                #     ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/referencePressureLocation'),
                'pRefCell': 0,
                # only for fluid
                'pRefValue': _kinematicPRef(self._db, self._rname, self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure')),  # RV-WR-3
                'residualControl': {
                    'p': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/absolute'),
                    'p_rgh': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/absolute'),
                    'U': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/absolute'),
                    'rho': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/density/absolute'),
                    'h': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/energy/absolute'),
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R|v2|f|km|kl|kt|epsilonm)"':
                        self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/turbulence/absolute'),
                    # For multiphase model
                    (_cloud_alpha_key() if is_dense_dpm else '"alpha.*"'): self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/volumeFraction/absolute'),
                    **{
                        specie: self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/species/absolute')
                        for specie in self._species.values()
                    }
                }
            }
        # Pressure correctors in a STEADY run.
        #
        # v13 reads the outer-loop dictionary as PIMPLE where the module has one
        # and falls back to SIMPLE only when PIMPLE is absent and the schemes are
        # steady (singleRegionSolutionControl.C:57). For the `fluid` module the
        # block IS PIMPLE even when steady, so nCorrectors is live — and the
        # writer never emitted it outside a transient run, which left
        # iglooWithFridges doing one pressure correction per iteration against a
        # tutorial that asks for two.
        #
        # The control is honoured as stated rather than guessed at. An earlier
        # version emitted it only when it differed from the schema default of 4,
        # as a way of telling "this case chose a value" from "nobody touched the
        # control" — but the GUI's own page save lands on 2 for a buoyant case
        # that never asked for anything, so the test selected exactly the wrong
        # cases. There is no signal here for user intent, and inventing one put
        # externalCoupledCavity on two correctors against a tutorial that says
        # nothing.
        #
        # Emitting it always is both simpler and safe: OpenFOAM's own default is
        # 1, so a case whose plan authors 1 (which is what the tutorial's silence
        # means, and what author_vof_numerics now writes) gets exactly today's
        # behaviour, stated out loud.
        try:
            _nCorr = self._db.getValue(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfCorrectors')
            if _nCorr is not None and str(_nCorr).strip():
                SIMPLE['nCorrectors'] = _nCorr
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('steady nCorrectors probe failed; emitting none',
                         exc_info=True)

        # Outer correctors in a steady run, for the same reason as nCorrectors
        # above: where the module's block is PIMPLE the key is read, and
        # simpleRushtonMRF's tutorial asks for two.
        #
        # Unlike nCorrectors, this one IS gated on differing from the schema
        # default — and that difference is deliberate. numberOfCorrectors
        # defaults to 4, a value the GUI's own page save can legitimately land
        # on, so "not the default" said nothing about intent there.
        # maxIterationsPerTimeStep defaults to 20, which is a TRANSIENT PIMPLE
        # figure: no steady tutorial in the corpus asks for it, and a steady run
        # doing twenty outer correctors per iteration is not a setting anyone
        # chooses by accident. So 20 here really does mean "untouched", and a
        # project that never sets it keeps emitting nothing, exactly as before.
        try:
            _nOuter = self._db.getValue(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/maxIterationsPerTimeStep')
            if _nOuter is not None and str(_nOuter).strip() not in ('', '20'):
                SIMPLE['nOuterCorrectors'] = _nOuter
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('steady nOuterCorrectors probe failed; emitting none',
                         exc_info=True)

        # The steady block reads the same tri-state the PIMPLE block does; the
        # guard below is only a fallback for a dynamic-mesh case that never
        # stated one.
        _meshPhi = self._solutionControl('correctMeshPhi')
        if _meshPhi is not None:
            SIMPLE['correctMeshPhi'] = _meshPhi
        if has_dynamic_mesh and 'correctMeshPhi' not in SIMPLE:
            SIMPLE['correctMeshPhi'] = 'no'
            
        # Fix (2026-06-12, Test 9 forwardStep): supersonic/transonic
        # compressible cases solved with the pressure-based 'fluid' module
        # need 'transonic yes;' in the PIMPLE/SIMPLE dict (cf. stock
        # tutorials/fluid/forwardStep). Without it the pressure equation uses
        # the subsonic (incompressible-like) flux linearization and the run
        # diverges at high Mach (negative T crash). Gate it on the presence
        # of supersonic boundary types so subsonic cases are unaffected.
        transonic = 'yes' if self._transonicPressure() else 'no'

        PIMPLE = {
                'momentumPredictor': momentumPredictor,
                'nNonOrthogonalCorrectors':
                    self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfNonOrthogonalCorrectors'),
                # only for fluid
                'nCorrectors': self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfCorrectors'),
                # only in single region case
                'nOuterCorrectors':
                    self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/maxIterationsPerTimeStep'),
                # moveMeshOuterCorrectors is authored on the Numerical
                # Conditions page (Solution Controls) rather than pinned here.
                # It was previously hardcoded 'yes' but never reached the file,
                # because the v13 writer did not pass the key through; now that
                # it does, a hardcoded default would state it for every case
                # when only 5 of the 33 VoF tutorials ask for it.
                # Authored-or-nothing: exactly ONE v13 tutorial (DTCHull)
                # states these, so a hardcoded 0 would put two keys into every
                # other VoF case's dictionary that its reference does not have.
                'nAlphaSpreadIter': self._readMultiphaseValue(
                    'numberOfAlphaSpreadIterations'),
                'nAlphaSweepIter': self._readMultiphaseValue(
                    'numberOfAlphaSweepIterations'),
                'maxCo': self._db.getValue('/runCalculation/runConditions/maxCourantNumber'),
                'maxAlphaCo': self._db.getValue('/runCalculation/runConditions/VoFMaxCourantNumber'),
                # only for fluid
                # 'pRefPoint': self._db.getVector(
                #     ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/referencePressureLocation'),
                'pRefCell': 0,
                # only for fluid
                'pRefValue': _kinematicPRef(self._db, self._rname, self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure')),  # RV-WR-3
                # Read, not restated. Both were literal 0.5, which matches
                # almost nothing in the corpus (see the schema comment).
                # Both are LTS pseudo-time controls, and both are OPTIONAL in
                # the reference cases: verticalChannelLTS states a smoothing
                # coefficient and deliberately no damping one, pitzDailyLTS
                # states neither. Falling back to a literal 0.5 wrote a control
                # the tutorial never chose, so the key is emitted only when the
                # case actually carries a value. _SENTINEL_UNSET is dropped by
                # the LTS pass-through in fv_solution_writers.
                'rDeltaTSmoothingCoeff': self._readRunCondition(
                    'rDeltaTSmoothingCoeff', _SENTINEL_UNSET),
                'rDeltaTDampingCoeff': self._readRunCondition(
                    'rDeltaTDampingCoeff', _SENTINEL_UNSET),
                'alphaTemp': self._readRunCondition('alphaTemp', _SENTINEL_UNSET),
                'alphaY': self._readRunCondition('alphaY', _SENTINEL_UNSET),
                'residualControl': {
                    'p': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/relative'),
                    },
                    'p_rgh': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/relative'),
                    },
                    'U': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/relative'),
                    },
                    'rho': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/density/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/density/relative'),
                    },
                    'h': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/energy/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/energy/relative'),
                    },
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R|v2|f|km|kl|kt|epsilonm)"': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/turbulence/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/turbulence/relative'),
                    },
                    # For multiphase model
                    (_cloud_alpha_key() if is_dense_dpm else '"alpha.*"'): {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/volumeFraction/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/volumeFraction/relative'),
                    },
                    **{
                        specie: {
                            'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/species/absolute'),
                            'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/species/relative')
                        }
                        for specie in self._species.values()
                    }
                }
            }
        # `consistent` (SIMPLEC) and `transonic` both default to `no` in
        # OpenFOAM, so emitting the negative is identical in behaviour to
        # omitting the key -- but it is not identical in the config comparison,
        # and the tutorials omit it. Neither key appears in ANY of the 33
        # incompressibleVoF tutorial fvSolution files; across all 299 they
        # appear 11 and 17 times respectively, always where the value is `yes`.
        # Emit them only when they say something.
        if consistent == 'yes':
            PIMPLE['consistent'] = consistent
        if transonic == 'yes':
            PIMPLE['transonic'] = transonic

        # Tri-state solution controls. Each is emitted only when the case states
        # it, so a project that leaves them alone produces exactly the output it
        # did before this block existed. `correctMeshPhi` is authored here too
        # and, when authored, wins over the dynamic-mesh path's hardcoded 'no'
        # further down.
        for _key in ('correctPhi', 'moveMeshOuterCorrectors',
                     'transportCorrectionFinal', 'correctMeshPhi',
                     # multiphaseEuler's trio. The schema, the page combos and
                     # the writer's multiphaseEuler branch all gained these
                     # together, but this loop is the only route from the DB
                     # into the PIMPLE dict — omit a key here and the control
                     # is driven, saved, and then silently ignored.
                     'faceMomentum', 'dragCorrection', 'VmDdtCorrection',
                     # boilingBed and the gasLiquid family state these two.
                     'transportPredictionFirst', 'simpleRho',
                     # SOL-009: fluidSolutionControl.C:47-49 frozen-flow switches
                     'flow', 'thermophysics', 'models'):
            _value = self._solutionControl(_key)
            if _value is not None:
                PIMPLE[_key] = _value

        # Numeric PIMPLE limits, authored-or-nothing. pipeBend pins the alpha
        # spread bounds, steamInjection asks for two energy correctors and
        # channel395 puts its pressure reference in cell 1001 — all three were
        # writer literals or absent entirely.
        for _key, _leaf in (('alphaSpreadMin', 'alphaSpreadMin'),
                            ('alphaSpreadMax', 'alphaSpreadMax'),
                            ('nEnergyCorrectors', 'energyCorrectors'),
                            ('pRefCell', 'pressureReferenceCell'),
                            ('_algoMaxCo', 'algorithmMaxCo'),
                            ('_algoMaxDeltaT', 'algorithmMaxDeltaT'),
                            # SOL-004 / SOL-005 (the writer gates minDeltaT on LTS)
                            ('_algoMinDeltaT', 'algorithmMinDeltaT'),
                            ('alphaSpreadDiff', 'alphaSpreadDiff')):
            try:
                _v = self._db.getValue(
                    NumericalDB.NUMERICAL_CONDITIONS_XPATH
                    + '/solutionControls/' + _leaf)
            except (LookupError, ValueError, TypeError, AttributeError):
                _v = ''
            if _v is not None and str(_v).strip():
                PIMPLE[_key] = str(_v).strip()

        # Pressure reference: OpenFOAM takes a cell index OR a point, never
        # both. The writer only ever emitted pRefCell, so the 8 VoF tutorials
        # that pin the reference at a POINT (sloshingTank3D and friends) could
        # not be reproduced.
        try:
            _pref_mode = self._db.getValue(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH
                + '/solutionControls/pressureReferenceMode')
        except (LookupError, ValueError, TypeError, AttributeError):
            _pref_mode = 'cell'
        if _pref_mode == 'point':
            PIMPLE.pop('pRefCell', None)
            PIMPLE['pRefPoint'] = self._db.getVector(
                ReferenceValuesDB.REFERENCE_VALUES_XPATH
                + '/referencePressureLocation')

        # FA-A24-1: a steady case takes SIMPLE as its source block
        # (fv_solution_writers.finalize) but v13 reads the same PIMPLE controls
        # there: findRefCell.C:43-46 (pRefCell/pRefPoint from the algorithm
        # dict), multiphaseEuler.C:56,62,112 (faceMomentum, nEnergyCorrectors
        # from pimple.dict(), steady or transient). The authored ones are copied.
        for _key in ('correctPhi', 'moveMeshOuterCorrectors', 'transportCorrectionFinal',
                     'faceMomentum', 'dragCorrection', 'VmDdtCorrection',
                     'transportPredictionFirst', 'simpleRho', 'flow', 'thermophysics', 'models',
                     'alphaSpreadMin', 'alphaSpreadMax', 'nEnergyCorrectors', 'pRefCell',
                     '_algoMaxCo', '_algoMaxDeltaT', '_algoMinDeltaT', 'alphaSpreadDiff'):
            if _key in PIMPLE:
                SIMPLE[_key] = PIMPLE[_key]
        if 'pRefPoint' in PIMPLE:
            SIMPLE.pop('pRefCell', None)
            SIMPLE['pRefPoint'] = PIMPLE['pRefPoint']

        # `correctMeshPhi no` only when the case has not stated it. It was
        # emitted for every dynamic-mesh case, including the 11 whose tutorials
        # say nothing about it — and a key the reference omits is a key the
        # reference did not choose.
        if has_dynamic_mesh and 'correctMeshPhi' not in PIMPLE:
            PIMPLE['correctMeshPhi'] = 'no'
        PIMPLE.update({k: v for k, v in remesh_stitch_switches(self._rname).items() if has_dynamic_mesh and self._solutionControl(k) is None})  # local-window remeshing stitches: yes/yes unless authored
        # Hydrostatic pressure split (ph_rgh): buoyant solvers that reference
        # ph_rgh (via prghTotalHydrostaticPressure BCs) only create/register the
        # ph_rgh field when the solution control asks for it. Without this the
        # field in 0/ph_rgh is never read and the BC fatals ("request for
        # volScalarField ph_rgh … failed", smallPoolFire2D).
        #
        # FF-0097. Emitted when the case CARRIES that boundary condition, not
        # when the pressure mode happens to be called ph_rgh -- the comment
        # above already named the BC as the thing that fatals, and the condition
        # underneath it asked about something else. Same predicate as the
        # ph_rgh solver entry and the 0/ph_rgh field.
        try:
            from foamflow.openfoam.v13.hydrostatic_pressure import (
                hydrostaticPressureRequired)
            if hydrostaticPressureRequired(self._db, self._rname):
                PIMPLE['hydrostaticInitialisation'] = 'yes'
                PIMPLE['nHydrostaticCorrectors'] = 5
        except (LookupError, ValueError, TypeError, AttributeError):
            pass


        energy_relax = _pageFactor(self, 'energy', 1)  # FF-1119a: a transient case writes only what it states
        energy_relax_final = _pageFactor(self, 'energyFinal', 1)
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver(self._rname)
            if cmd and cmd.solver_module == 'multiphaseEuler':
                # Stabilising defaults for the stiff phase-coupled system, but
                # only while the user has left the factor at the schema default
                # (0.9). An explicitly authored value must win, or a tutorial
                # that needs no relaxation at all (hydrofoil: equations ".*" 1)
                # can never be reproduced from the GUI.
                if _at_schema_default(energy_relax, '0.9'):
                    energy_relax = 0.7
                if _at_schema_default(energy_relax_final, '0.9'):
                    energy_relax_final = 0.7
                # multiphaseEuler phase-momentum stabilisation (matches the
                # tutorials). dragCorrection makes the inter-phase drag implicit,
                # keeping the momentum matrix diagonal non-zero when a phase
                # fraction -> 0 (e.g. a bubble column full of the continuous phase)
                # — without it the DILU/GAMG smoother hits a zero-diagonal
                # (calcReciprocalD divide-by-zero) FPE at the first steps.
                # setdefault, NOT assignment: the tri-state loop above has
                # already put the case's OWN choice in PIMPLE, and overwriting
                # it made every Euler case emit the same three values whatever
                # its tutorial said. LBend asks for `faceMomentum yes` and got
                # `no`; six tutorials ask for `VmDdtCorrection no` and got
                # `yes`. These remain the fallback for a case that states
                # nothing, which is what the stabilisation argument above is
                # actually about.
                # Nothing is defaulted here any more.
                #
                # These were assignments, which made every Euler case emit the
                # same three values whatever its tutorial said — LBend asks for
                # `faceMomentum yes` and got `no`. Falling back to them when the
                # case is SILENT is no better: OpenFOAM's own defaults are
                # faceMomentum no / VmDdtCorrection no / dragCorrection no, and
                # the tutorials that say nothing are asking for exactly that.
                # Stating `VmDdtCorrection yes` on a case whose reference is
                # silent is a different momentum equation, not a safety margin.
                #
                # NOTE: the original stabilisation argument (implicit drag keeps
                # the momentum matrix diagonal non-zero as a phase fraction goes
                # to 0) is real, but it belongs to cases that ASK for it. Worth
                # re-checking the Euler solver runs after this change.
                pass
                # nOuterCorrectors is NOT pinned here any more.
                #
                # This path used to force 3 unconditionally, because the old GUI
                # defaults (nOuterCorrectors 20 / nCorrectors 4) over-corrected
                # the stiff phase-coupled system and drove it to NaN. That
                # justification is spent: the schema default is now 1/2, so the
                # hazard the pin protected against no longer exists.
                #
                # The pin also made the value impossible to author, and the Euler
                # tutorials do not agree on one number — they ask for 1
                # (Grossetete, damBreak4phase, mixerVessel2D, titaniaSynthesis,
                # wallBoiling*), 2 (bubblePipe, steamInjection), 3 (bubbleColumn,
                # hydrofoil, pipeBend) or 5 (bubbleColumnEvaporating*).
                #
                # Guarding with `_at_schema_default` cannot fix that: with the
                # default at 1, a case that genuinely wants 1 is indistinguishable
                # from one that set nothing, and would silently get 3. So the
                # global value from the Numerical Conditions page simply stands,
                # and every Euler case states its own count like any other case.
                # Same rule as the relaxation factors above: honour an
                # explicitly authored corrector count (hydrofoil needs 3).
                _authored_ncorr = None
                try:
                    _authored_ncorr = self._db.getValue(  # LWB-016: the page's own count,
                        NumericalDB.NUMERICAL_CONDITIONS_XPATH  # not the alpha corrector count
                        + '/numberOfCorrectors')
                except (LookupError, ValueError, TypeError):
                    _authored_ncorr = None
                PIMPLE['nCorrectors'] = (
                    int(_authored_ncorr)
                    if _authored_ncorr and not _at_schema_default(_authored_ncorr, '1')
                    else 1)
                if _mp_strict_alpha:  # NUM-D4: nCorrectors stays the page's value
                    # PF-15: no correctPhi here. v13's default is mesh.dynamic() (fluidSolver.C:63-67), so a
                    # static mesh has none; the page's own choice is written with the other switches.
                    pass
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('Euler PIMPLE tuning probe failed; keeping GUI defaults', exc_info=True)

        relaxationFactors = {
                'fields': {
                    'p': _pageFactor(self, 'pressure'),
                    'pFinal': _pageFactor(self, 'pressureFinal'),
                    'p_rgh': _pageFactor(self, 'pressure'),
                    'p_rghFinal': _pageFactor(self, 'pressureFinal'),
                    'rho': _pageFactor(self, 'density'),
                    'rhoFinal': _pageFactor(self, 'densityFinal'),
                },
                'equations': {
                    'U': _pageFactor(self, 'momentum'),
                    'UFinal': _pageFactor(self, 'momentumFinal'),
                    'h': energy_relax,
                    'hFinal': energy_relax_final,
                    'e': energy_relax,
                    'eFinal': energy_relax_final,
                    r'"h(|\..*)"': energy_relax,
                    r'"h(|\..*)Final"': energy_relax_final,
                    r'"e(|\..*)"': energy_relax,
                    r'"e(|\..*)Final"': energy_relax_final,
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R|v2|f|km|kl|kt|epsilonm)"':
                        _pageFactor(self, 'turbulence'),
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R|v2|f|km|kl|kt|epsilonm)Final"':
                        _pageFactor(self, 'turbulenceFinal'),
                    **{
                        specie: _pageFactor(self, 'species')
                        for specie in self._species.values()
                    },
                    **{
                        f'{specie}Final': _pageFactor(self, 'speciesFinal')
                        for specie in self._species.values()
                    },
                    'age': _pageFactor(self, 'momentum'),
                }
            }
            
        fieldBounds = {
                'p': '1e-06 1e+10',
                'rho': '1e-06 1e+10',
                'h': '1e-06 1e+10',
                'e': '1e-06 1e+10',
                'rhoE': '1e-06 1e+10',
                'T': '1e-06 3e+4',
                'U': '3e+4',
            }
        
        # For multiphase model
        for mid in self._region.secondaryMaterials:
            material = MaterialDB.getOpenfoamName(mid)
            relaxationFactors['equations'][f'alpha.{material}'] = _pageFactor(self, 'volumeFraction'
                )
            relaxationFactors['equations'][f'alpha.{material}Final'] = _pageFactor(self, 'volumeFractionFinal'
                )

        # Euler phase change (fvModels phaseChange, e.g. heatTransferLimited /
        # massDiffusionLimited): the model REQUIRES a 'phaseChange:mDot' field
        # relaxation factor to exist (steamInjection ships 1 = unrelaxed).
        try:
            _settings = ModelsDB.getConstantFvModels(self._db)
            _phase_change = _settings.get('phaseChange', {})
            if _is_mp_euler and _phase_change.get('enabled'):
                relaxationFactors['fields']['phaseChange:mDot'] = '1'
            # RV-X4-1: the structured wallBoiling group (fvModels/wallBoiling).
            # phaseSurfaceBoiling.C:214 looks up '<name>:mDot' (name + ":mDot",
            # .C:350; fatal with no entry, solution.C:278-293; boilingBed
            # fvSolution:91). wallBoiling.C looks up none. The entry name is
            # the model name (fv_models_constant._structuredWallBoiling).
            _wb_group = _settings.get('wallBoiling') or {}
            if (_is_mp_euler and _wb_group.get('enabled')
                    and (_wb_group.get('model') or '').strip() == 'phaseSurfaceBoiling'):
                relaxationFactors['fields']['phaseSurfaceBoiling:mDot'] = '1'
            # STRUCTURED wall-boiling models (per_wall_boiling → wallBoilingModels):
            # each phase-change / surface-boiling model looks up '<name>:mDot' and
            # requires the relaxation entry.
            if _is_mp_euler:
                _wbm = ModelsDB.MODELS_XPATH + '/fvModels/wallBoilingModels'
                if self._db.exists(_wbm) and (self._db.getValue(_wbm) or '').strip():
                    import yaml as _y_wbm
                    _models = _y_wbm.safe_load(self._db.getValue(_wbm)) or []
                    for _mdl in (_models if isinstance(_models, list) else []):
                        if not isinstance(_mdl, dict):
                            continue
                        _kind = str(_mdl.get('kind', ''))
                        if 'PhaseChange' in _kind or 'SurfaceBoiling' in _kind:
                            _nm = _mdl.get('name') or _kind
                            relaxationFactors['fields'][f'{_nm}:mDot'] = '1'
        except Exception as exc:
            writer_fault('fv_solution.build', exc); logger.debug('phaseChange mDot relaxation probe failed', exc_info=True)

        # Euler population balance: the solver looks up a per-balance corrector
        # block named after the balance, plus a linear solver for the f-group
        # fields (pipeBend/bubblePipe fvSolution).
        try:
            if _is_mp_euler and _pbeOn(
                    self._rname, self._db):  # MRMP: the region's own population balance
                from foamflow.coredb.region_db import RegionDB
                _pbe_xp = (RegionDB.getXPath(self._region.rname)
                           + '/phaseInteractions/interactionModels/eulerEuler/populationBalance')
                # AUD-124: a blank name falls back like an absent one.
                _pbe_name = ((self._db.getValue(_pbe_xp + '/name')
                              if self._db.exists(_pbe_xp + '/name') else '').strip()
                             or 'bubbles')
                solvers[r'"f.*"'] = {
                    'solver': 'PBiCGStab',
                    'preconditioner': 'DILU',
                    'tolerance': '1e-6',
                    'relTol': '0',
                }
                # LWB-122: authored on the Pop. Balance tab (default 1,
                # populationBalanceModelI.H:35).
                _sui = (self._db.getValue(_pbe_xp + '/sourceUpdateInterval')
                        if self._db.exists(_pbe_xp + '/sourceUpdateInterval') else ''); _ctl = _pbeSolverControls(self._db, _pbe_xp)  # noqa: E702
                solvers[_pbe_name] = {
                    'nCorrectors': _ctl['nCorrectors'],
                    'tolerance': _ctl['tolerance'],
                    'scale': _ctl['scale'],
                    'solveOnFinalIterOnly': _ctl['solveOnFinalIterOnly'],
                    'sourceUpdateInterval': int(_sui) if str(_sui or '').strip().isdigit() else 1,
                }
        except Exception as exc:
            writer_fault('fv_solution.build', exc, dropped=True); logger.debug('Euler PBE fvSolution entries skipped', exc_info=True)

        absolute = self._db.getValue(f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/convergenceCriteria/scalar/absolute')
        relative = self._db.getValue(f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/convergenceCriteria/scalar/relative')
        SIMPLE['residualControl']['scalar'] = absolute
        PIMPLE['residualControl']['scalar'] = {
            'tolerance': absolute,
            'relTol': relative
        }

        relaxationFactors['equations']['scalar'] = _pageFactor(self, 'scalar'
            )
        relaxationFactors['equations']['scalarFinal'] = _pageFactor(self, 'scalarFinal'
            )

        # Steady (SIMPLE) runs: drop the '<field>Final' relaxation entries.
        # Foundation 13 consults '<name>Final' on the FINAL iteration (the one
        # triggered when residualControl is met), so 'UFinal 1' etc. make that
        # last sweep fully UNRELAXED — a stiff steady case (roomResidenceTime)
        # converges, takes one unrelaxed sweep and FPEs. The steady tutorials
        # ship no Final entries; only transient PIMPLE needs Final semantics.
        if not GeneralDB.isTimeTransient():
            for bucket in ('fields', 'equations'):
                if bucket in relaxationFactors:
                    relaxationFactors[bucket] = {
                        k: v for k, v in relaxationFactors[bucket].items()
                        if not k.rstrip('"').endswith('Final')
                    }

        # Second half of the high-speed package selected above: SIMPLEC carries
        # the pressure correction itself, so p must NOT also be under-relaxed
        # (0.3 + SIMPLEC stalls), and the energy equation must be relaxed.
        if highSpeedSteady:
            for _pField in ('p', 'p_rgh'):
                if _pField in relaxationFactors['fields']:
                    relaxationFactors['fields'][_pField] = '1'
        if highSpeedFluid:
            # The single most important entry, and the least obvious: relaxing
            # the pressure EQUATION at 1. It looks like a no-op and is not --
            # fvMatrix::relax() is skipped ENTIRELY when a field has no entry
            # here, and relax() does more than scale the diagonal by 1/alpha:
            # it sums the off-diagonal coefficients and tops the diagonal up to
            # restore diagonal dominance. A transonic pressure matrix loses
            # dominance through its convective term, and without this top-up
            # the solve is unsolvable -- squareBend dies on outer iteration 2
            # with every other setting already matching the tutorial, and
            # converges in 126 iterations once this one line is added.
            relaxationFactors['equations']['p'] = '1'
            if GeneralDB.isTimeTransient():
                # PIMPLE consults '<name>Final' on the final outer iteration, so
                # a transient run needs the same top-up there or the last sweep
                # of every time step is the unconditioned one.
                relaxationFactors['equations']['pFinal'] = '1'
            # No density relaxation in transonic mode: it decouples rho from
            # the pressure equation that is now solving for it. The transonic
            # tutorials relax no density at all.
            for _rField in ('rho', 'rhoFinal'):
                relaxationFactors['fields'].pop(_rField, None)
            # WB-017: the energy relaxation is written as entered; ticking
            # High-speed compressible sets it to 0.9 (general_page.py).

        # Explicit user overrides are applied AFTER the steady Final-strip:
        # the strip removes the writer's DEFAULT Final entries (safety), but a
        # user who deliberately set a finalFactor override must win last.
        self._applyRelaxationOverrides(relaxationFactors); from foamflow.openfoam.system.region_numerics import applyEnergyRelaxation; applyEnergyRelaxation(self, relaxationFactors); _dropUnsetFactors(relaxationFactors)  # GG-209 (M), FF-1119a

        # FA-A73-2: PIMPLE.residualControl is the run's convergence criterion
        # (endIfConverged) whatever nOuterCorrectors is, so it is kept with one
        # outer corrector too (pimpleSingleRegionControl.C:106-124).

        _add_dynamic_lagrangian_solvers(solvers)  # MOD-008
        _apply_solver_group_rules(self, solvers)  # WB-018, PBE f/kappa, turbulence group
        _with_coupled_momentum(self, solvers)  # GG-241
        self._data = self._writer.finalize(
            GeneralDB.isTimeTransient(), solvers, SIMPLE, PIMPLE,
            relaxationFactors, fieldBounds, self._db, self._region)

        return self

    def _applyRelaxationOverrides(self, relaxationFactors):
        field_relaxation_targets = {'p', 'p_rgh', 'rho'}
        user_keys = {}

        for override in NumericalDB.iterRelaxationOverrides(self._db):
            field = override['field']
            if not field:
                continue

            target = override['target']
            if target == 'auto':
                bucket = 'fields' if field in field_relaxation_targets else 'equations'
            elif target in ('fields', 'equations'):
                bucket = target
            else:
                continue

            factor = override['factor']
            finalFactor = override['finalFactor']
            for key, value in ((_relaxation_key(field), factor),
                               (_relaxation_key(field, final=True), finalFactor)):
                if not value:
                    continue
                # WB-099 / WB-136: OpenFOAM tries exact keywords before
                # patterns (v13 dictionary.C:577-595 lookupEntryPtr: hashedEntries_ first,
                # then patternEntries_), so a writer default such as
                # 'alpha.solids 0.7' shadowed the user's '".*" 1'. The user's
                # row removes the writer's exact keys it fully matches; keys
                # the user set in another row stay.
                kept = user_keys.setdefault(bucket, set())
                _drop_shadowed_defaults(relaxationFactors[bucket], key, kept)
                relaxationFactors[bucket][key] = value
                kept.add(key)

    def _pRefValue(self):
        """FA-RL1-3: the Reference Values pressure (Pa) in the units of the
        solved p. incompressibleFluid solves the kinematic p/rho
        (incompressibleFluid.C:76) and setReference writes pRefValue into it
        unchanged (findRefCell.C:119), so it is divided by the reference
        density there, the density results use to show that p in Pa."""
        value = self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure')
        try:
            from foamflow.openfoam import solver as _solver
            if _solver.findSolver(self._rname).solver_module != 'incompressibleFluid' or float(value) == 0:
                return value
            rho = float(self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/density'))
            return f'{float(value) / rho:.10g}' if rho > 0 else value
        except Exception:  # noqa: BLE001 - unresolved solver or text: as entered
            logger.debug('pRefValue kept as entered', exc_info=True)
            return value

    def _isTransonic(self) -> bool:
        """A compressible case with a supersonic in/outflow boundary runs the
        `fluid`/PIMPLE pressure equation in transonic mode (`transonic yes;`),
        which makes the p matrix ASYMMETRIC (the convective flux linearization
        adds off-diagonal terms)."""
        try:
            if not GeneralDB.isCompressible():
                return False
            # A user-declared high-speed case wins outright. The patch-type probe
            # below can only see a regime declared at a BOUNDARY; squareBend
            # accelerates to Mach 0.99 INSIDE a duct whose inlet and outlet are
            # both subsonic, so no boundary heuristic can ever detect it. v13
            # uses the single `transonic` flag for transonic AND supersonic
            # (forwardStep at M=3 sets exactly the same key), hence one flag.
            try:
                if self._db.getValue('/general/highSpeedCompressible') == 'true':
                    return True
            except (LookupError, ValueError, TypeError):
                pass
            from foamflow.services.boundary.boundary_service import BoundaryService
            from foamflow.coredb.boundary_db import BoundaryDB as _BDB, BoundaryType as _BT
            for _bm in BoundaryService.getBoundariesIn(self._region.rname):
                if _BDB.getBoundaryType(_bm.boundary.bcid) in (
                        _BT.SUPERSONIC_INFLOW, _BT.SUPERSONIC_OUTFLOW):
                    return True
        except Exception as exc:
            writer_fault('fv_solution._isTransonic', exc); logger.debug('transonic probe failed; assuming subsonic', exc_info=True)
        return False

    def _constructSolversP(self):
        is_symmetric_p = False
        is_transonic_fluid = False
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver(self._rname)
            if cmd and cmd.solver_module == 'fluid' and self._transonicPressure():
                is_transonic_fluid = True
            # 'fluid' (OF13 modular compressible solver) assembles a SYMMETRIC
            # p/pcorr matrix in its pressure equation; DILU is rejected at
            # runtime ("Unknown symmetric matrix preconditioner DILU" —
            # shockTube/forwardStep/buoyantCavity tutorial validation).
            # Density-based shockFluid remains asymmetric. A TRANSONIC fluid
            # case is also asymmetric (supersonic BC -> transonic yes), so
            # PCG/GAMG fatal "Unknown asymmetric matrix solver PCG"
            # (forwardStep, prism) — exclude it from the symmetric assumption.
            if (cmd.solver_module in _SYMMETRIC_P_MODULES or cmd.physics_family in _SYMMETRIC_P_FAMILIES) and not self._transonicPressure():  # T8-S6: one module list
                is_symmetric_p = True
        except Exception as exc:
            writer_fault('fv_solution._constructSolversP', exc); logger.debug('solver probe failed; assuming asymmetric p matrix (DILU)', exc_info=True)

        if is_transonic_fluid:
            # A TRANSONIC pressure matrix defeats PBiCGStab outright. On
            # squareBend it burns the full 1000-iteration default cap and comes
            # back WORSE than it started ("Solving for p, Initial residual =
            # 0.966 ... Final residual = 60.5, No Iterations 1000"), so the
            # outer loop is handed garbage and the run dies within a few
            # iterations. GAMG solves the identical matrix in ~127. DILU is the
            # smoother because the matrix is asymmetric (DIC/GaussSeidel are
            # symmetric-only and are rejected at runtime).
            #
            # No minIter/maxIter here on purpose: the writer's usual
            # 'maxIter 5' truncates GAMG mid-V-cycle and it FPEs on the second
            # outer iteration. The transonic tutorials ship no iteration cap.
            default_config = {
                'solver': 'GAMG',
                'smoother': 'DILU',
                'tolerance': '1e-08',
                'relTol': '0.1',
            }
        elif GeneralDB.isCompressible() and not is_symmetric_p:
            default_config = {
                'solver': 'PBiCGStab',
                'preconditioner': 'DILU',
                'tolerance': TOLERANCE_PRESSURE,
                'relTol': '0.1',
                # no minIter: v13 default 0 (lduMatrixSolver.C:161)
            }
        else:
            default_config = {
                'solver': 'PCG',
                'preconditioner': {
                    'preconditioner': 'GAMG',
                    'smoother': 'DIC',
                    'tolerance': '1e-5',
                    'relTol': '0.1',
                },
                'tolerance': TOLERANCE_PRESSURE,
                'relTol': '0.1',
                # no minIter: v13 default 0 (lduMatrixSolver.C:161)
            }
        return self._read_solver_config('p', default_config)

    def _getMULESSettings(self) -> dict:
        """Return MULES alpha-control settings for OpenFOAM v13.

        v13 alpha control uses MULESCorr (and the surrounding alpha block
        already supplies nAlphaSubCycles / nLimiterIter / cAlpha). The legacy
        MULESMode keyword is replaced by MULESCorr (yes/no).
        """
        use_semi = self._db.getValue(
            _mpx(self._rname)
            + '/useSemiImplicitMules') == 'true'
        settings = {
            'MULESCorr': 'yes' if use_semi else 'no',
        }
        # GG-445/GG-669/GG-697/GG-509: optional limiter controls. With a
        # `MULES` sub-dictionary v13 reads nIter/tolerance/globalBounds/
        # extremaCoeff from it (MULES.C:43-73), so the iteration count moves
        # in as nIter and build() drops the flat nLimiterIter.
        mules = {}
        for leaf, key in (('mulesTolerance', 'tolerance'),
                          ('mulesExtremaCoeff', 'extremaCoeff')):
            value = self._readMultiphaseValue(leaf)
            if value is not _SENTINEL_UNSET:
                mules[key] = value
        if self._readMultiphaseValue('mulesGlobalBounds') == 'true':
            mules['globalBounds'] = 'yes'
        # SOL-008: MULES.C:50-55 smoothingCoeff / boundaryExtremaCoeff (default 0).
        for leaf, key in (('mulesSmoothingCoeff', 'smoothingCoeff'),
                          ('mulesBoundaryExtremaCoeff', 'boundaryExtremaCoeff')):
            value = self._readMultiphaseValue(leaf)
            if value is not _SENTINEL_UNSET:
                mules[key] = value
        if mules:
            settings['MULES'] = {
                'nIter': self._db.getValue(_mpx(self._rname)
                                           + '/numberOfMulesIterations'),
                **mules}
        # SOL-006: compressibleVoF.C:52-53 / phaseSystem.C:437-438 (default 1e-4).
        _vdot = self._readMultiphaseValue('vDotResidualAlpha')
        if _vdot is not _SENTINEL_UNSET:
            settings['vDotResidualAlpha'] = _vdot
        # SOL-007: phaseSystem.C:441 `clip` defaults true, so only "no" is stated.
        # FA-A13-3: only multiphaseEuler reads it (phaseSystem.C:442).
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        if (self._readMultiphaseValue('alphaClip') == 'false'
                and is_multiphase_euler(rname=self._rname)):
            settings['clip'] = 'no'
        return settings


    def _constructSolversH(self):
        if self._region.isSolid():
            default_config = {
                'solver': 'PBiCGStab',
                'preconditioner': {
                    'preconditioner': 'GAMG',
                    'smoother': 'DIC',
                    'tolerance': '1e-5',
                    'relTol': '0.1',
                },
                'tolerance': TOLERANCE_FIELD,
                'relTol': '0.1',
                # no minIter: v13 default 0 (lduMatrixSolver.C:161)
                }
        else:
            default_config = {
                'solver': 'PBiCGStab',
                'preconditioner': {
                    'preconditioner': 'GAMG',
                    'smoother': 'DILU',
                    'tolerance': '1e-5',
                    'relTol': '0.1',
                },
                'tolerance': TOLERANCE_FIELD,
                'relTol': '0.1',
                # no minIter: v13 default 0 (lduMatrixSolver.C:161)
                }
        try:
            # A melting front moves by the energy residual: a loose normalised tolerance lets a quiet
            # step skip the solve (planning/pcm/02_GATE1_RESULT.md). User settings below still win.
            from foamflow.coredb.solidification_db import pcm_enabled_in_region
            if pcm_enabled_in_region(self._db, self._rname):
                default_config['tolerance'] = '1e-12'
                default_config['relTol'] = '0'
        except Exception as exc:
            writer_fault('fv_solution._constructSolversH', exc); logger.debug('PCM energy tolerance probe failed', exc_info=True)
        return self._read_solver_config('energy', default_config)

    def _constructShockFluidSolution(self):
        """fvSolution for shockFluid — no SIMPLE/PIMPLE, mostly explicit."""
        default_shock = {
            'solver': 'smoothSolver',
            'smoother': 'GaussSeidel',
            'tolerance': '1e-06',
            'relTol': '0',
        }
        shock_config = self._read_solver_config('shock', default_shock)
        energy_config = self._read_solver_config('energy', shock_config)
        # WB-087: a Final Corrector Override splits the Final names into their
        # own entry, as shockFluid/movingCone writes `"(U|e)Final" {$U; relTol 0;}`.
        # Without one the combined block is written exactly as before.
        shock_final = self._finalOverrides('shock')
        energy_final = self._finalOverrides('energy', fallback_group='shock')
        solvers = {
            '"(rho|rhoU|rhoE|rhoFinal|rhoUFinal|rhoEFinal)"': {
                'solver': 'diagonal',
            },
        }
        if shock_final:
            solvers['"(U|k|epsilon|omega|nuTilda)"'] = shock_config
            solvers['"(UFinal|kFinal|epsilonFinal|omegaFinal|nuTildaFinal)"'] = \
                _final_corrector(shock_config, shock_final)
        else:
            solvers['"(U|k|epsilon|omega|nuTilda|UFinal|kFinal|epsilonFinal|omegaFinal|nuTildaFinal)"'] = shock_config
        if energy_final:  # LWB-107: e follows the Energy group
            solvers['e'] = energy_config
            solvers['eFinal'] = _final_corrector(energy_config, energy_final)
        else:
            solvers['"(e|eFinal)"'] = energy_config
        self._data = {'solvers': solvers}
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            self._data['shockFluid'] = {}
            # A shockFluid case with a moving mesh cannot use the fully-explicit
            # rho/rhoU/rhoE formulation: mesh motion needs the pressure-corrected
            # PIMPLE (correctPhi to conserve the swept flux, transonic for the
            # compressible pressure eqn, and a p/pcorr solver). Without it the
            # momentum predictor drives rho->0 and FPEs in mu/rho (nuEff), e.g.
            # shockFluid/movingCone. Non-moving shockFluid keeps the explicit
            # formulation unchanged.
            try:
                from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
                from foamflow.base.dynamic_mesh.dynamic_mesh import resolveMoverType, MoverType
                _is_moving = resolveMoverType(DynamicMeshService().getDynamicMesh()) != MoverType.NONE
            except Exception as exc:
                writer_fault('fv_solution._constructShockFluidSolution', exc); _is_moving = False
            if _is_moving:
                self._data['solvers'].update({
                    # FA-RL7-6: no p, pFinal or pcorr entries: shockFluid solves no pressure
                    # equation (pressureCorrector.C:31-35 sets p = rho/psi) and moveMesh.C
                    # has no correctPhi/pcorr solve, so the entries were inert.
                    #
                    #
                    #
                    '"cellMotionU.*"': {'solver': 'PCG', 'preconditioner': 'DIC',
                                        'tolerance': '1e-08', 'relTol': '0'},
                })
                self._data['PIMPLE'] = {
                    'momentumPredictor': 'yes',
                    'correctPhi': 'yes',
                    'transonic': 'yes',
                    # FA-A24-4: the page's counts; the former literals
                    # (movingCone's) are the defaults.
                    'nOuterCorrectors': _mp_count(self._db, _NOUTER, '1', 1),
                    'nCorrectors': _mp_count(self._db, _NCORR_PIMPLE, '1', 2),
                    'nNonOrthogonalCorrectors': _mp_count(self._db, _NNONORTH, '0', 0),
                }
                # Density bounds: the user's if stated, else the historical
                # literals. movingCone's tutorial pins 0.1/100 and these were
                # hardcoded at 1e-6/1e6, three orders out on both ends.
                # FA-RG-11: rhoMin / rhoMax are not written; shockFluid reads neither and
                # v13 refuses them elsewhere (pressureReference.C:95-104: "no longer
                # supported").
            else:
                # A NON-MOVING shockFluid case is fully explicit in
                # rho/rhoU/rhoE: it has no PIMPLE pressure-correction loop.
                # Writing `momentumPredictor yes` forced an implicit U solve
                # that FPEs inside shockFluid::momentumPredictor
                # (biconic25-55Run35 died at 12 steps; with the dict reduced it
                # runs clean).
                #
                # The dict is NOT emptied, though. It was, on the belief that
                # these tutorials carry nothing but the time-scale caps —
                # diffuserIntake's fvSolution is `PIMPLE { nOuterCorrectors 1; }`
                # and clearing the block dropped the only key it has.
                self._data['PIMPLE'] = {}
                try:
                    _outer = self._db.getValue(
                        NumericalDB.NUMERICAL_CONDITIONS_XPATH
                        + '/maxIterationsPerTimeStep')
                except (LookupError, ValueError, TypeError):
                    _outer = ''
                if _outer is not None and str(_outer).strip():
                    self._data['PIMPLE']['nOuterCorrectors'] = _outer
                # biconic25-55Run35's whole fvSolution is the two time-scale
                # bounds, so clearing the block dropped exactly what it states.
                # PUBLIC names here: this branch builds the block itself and
                # is emitted as-is, so there is no run-conditions value to
                # collide with and no writer pass to rename them.
                for _k, _leaf in (('maxCo', 'algorithmMaxCo'),
                                  ('maxDeltaT', 'algorithmMaxDeltaT')):
                    try:
                        _v = self._db.getValue(
                            NumericalDB.NUMERICAL_CONDITIONS_XPATH
                            + '/solutionControls/' + _leaf)
                    except (LookupError, ValueError, TypeError):
                        _v = ''
                    if _v is not None and str(_v).strip():
                        self._data['PIMPLE'][_k] = str(_v).strip()

            # maxCo/maxDeltaT are NOT written here.
            #
            # They were, because a shockFluid case whose time scale was
            # unbounded ran away (biconic25-55Run35 climbed to 3.7e-07, then
            # collapsed to 4.7e-32 and FPE'd in thermophysicalPredictor). But no
            # shockFluid tutorial puts them in fvSolution — they all bound the
            # step from controlDict, the same place OpenFOAM's adjustTimeStep
            # machinery reads. The real defect was that controlDict never
            # emitted maxDeltaT at all, so the cap the workaround supplied had
            # simply gone missing from where it belongs. control_dict.py now
            # writes it, and this duplicate would only add keys the reference
            # case does not have.

    def _densityLimits(self):
        """(rhoMin, rhoMax) as authored on Numerical Conditions > Solution
        Controls, each '' when the user left the bound open."""
        values = []
        for _leaf in ('densityMin', 'densityMax'):
            try:
                _v = self._db.getValue(
                    NumericalDB.NUMERICAL_CONDITIONS_XPATH
                    + '/solutionControls/' + _leaf)
            except (LookupError, ValueError, TypeError):
                _v = ''
            values.append(str(_v).strip() if _v is not None else '')
        return values[0], values[1]

    def _meshCellCount(self) -> int:
        """Cell count from constant/<region>/polyMesh/owner header (0 if
        unreadable)."""
        import re as _re
        from foamflow.openfoam.file_system import FileSystem
        try:
            owner = FileSystem.constantPath(self._rname) / 'polyMesh' / 'owner'
            head = open(owner, 'rb').read(4096).decode('utf-8', 'ignore')
            m = _re.search(r'nCells:\s*(\d+)', head)
            return int(m.group(1)) if m else 0
        except (OSError, ValueError):
            return 0

    def _constructStructuralSolution(self):
        """fvSolution for solidDisplacement — stressAnalysis block."""
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13

        # GAMG needs nCellsInCoarsestLevel strictly below the mesh size to
        # build at least one coarse level (beamEndLoad is 12 cells; its
        # tutorial ships nCellsInCoarsestLevel 6 = nCells/2) — clamp to half
        # the cell count, capped at the 20 default.
        _ncells = self._meshCellCount()
        _coarsest = min(20, max(1, _ncells // 2)) if _ncells else 20

        self._data = {
            'solvers': {
                '"(D|T|DFinal|TFinal)"': {
                    'solver': 'GAMG',
                    'tolerance': '1e-06',
                    'relTol': '0.1',
                    'smoother': 'GaussSeidel',
                    'nCellsInCoarsestLevel': str(max(1, _coarsest)),
                },
            },
        }

        _with_authored_d_solver(self)  # GG-054/GG-058
        # Read the stress-analysis controls rather than restating them. All
        # three were literals here, so beamEndLoad -- which asks for
        # `compactNormalStress no` and `accelerationFactor 1.9` -- was solved
        # with the compact stress form and no over-relaxation whatever the user
        # chose, because there was nothing to choose with.
        _stress = _structural_numerics_xpath(self)  # FF-0769: the region block in a multi-region case
        # MA-013 (user decision "Only user-set keys"): v13's plateHole writes
        # only `compactNormalStress` in PIMPLE. That key has no OpenFOAM
        # default (a plain lookup), so it is always written; the other three
        # are written only when the user moved them off the schema default.
        block = {
            'compactNormalStress':
                'yes' if self._readStructuralBool(
                    _stress + '/compactNormalStress', True) else 'no',
        }

        def _user_set(leaf, default):
            value = self._readStructuralValue(_stress + '/' + leaf, default)
            try:
                if float(value) == float(default):
                    return None
            except (TypeError, ValueError):
                pass
            return value

        # SOL-010: solidDisplacement.C:58 reads nCorrectors (default 1).
        for key, leaf, default in (('nCorrectors', 'correctors', '1'),
                                   ('D', 'correctorTolerance', '0'),
                                   ('accelerationFactor', 'accelerationFactor', '1')):
            value = _user_set(leaf, default)
            if value is not None:
                block[key] = value
        self._data['PIMPLE' if is_v13 else 'stressAnalysis'] = _with_structural_switches(self, block)  # AB1-D1

    def _readMultiphaseValue(self, leaf):
        """A `/numericalConditions/multiphase/<leaf>` value, or None when the
        case never stated one (the writers drop a None rather than emit it)."""
        try:
            value = self._db.getValue(
                _mpx(self._rname) + '/' + leaf)
        except (LookupError, ValueError, TypeError, AttributeError):
            return _SENTINEL_UNSET
        return str(value).strip() if value is not None and str(value).strip()             else _SENTINEL_UNSET

    def _readRunCondition(self, leaf, fallback):
        """A `/runCalculation/runConditions/<leaf>` value, or the writer's own
        historical literal for projects saved before the element existed."""
        xpath = f'/runCalculation/runConditions/{leaf}'
        try:
            if self._db.exists(xpath):
                value = self._db.getValue(xpath)
                if str(value).strip():
                    return str(value).strip()
        except Exception as exc:
            writer_fault('fv_solution._readRunCondition', exc); logger.debug('run condition %s unreadable; using %s', xpath,
                         fallback, exc_info=True)
        return fallback

    def _readStructuralValue(self, xpath, fallback):
        """DB value, or the writer's historical literal for older projects.

        `structuralSolid` is minOccurs="0", so a project saved before it existed
        has no such element and getValue raises. Falling back to the previous
        hardcoded value keeps those projects byte-identical.
        """
        try:
            if self._db.exists(xpath):
                value = self._db.getValue(xpath)
                if str(value).strip():
                    return str(value).strip()
        except Exception as exc:
            writer_fault('fv_solution._readStructuralValue', exc); logger.debug('structural solid control %s unreadable; using %s',
                         xpath, fallback, exc_info=True)
        return fallback

    def _readStructuralBool(self, xpath, fallback):
        raw = self._readStructuralValue(xpath, str(fallback).lower())
        return str(raw).strip().lower() in ('true', 'yes', 'on', '1')

    def _generateFilmSolution(self):
        """GG-250 / GG-251 / GG-252: the v13 film tutorials' fvSolution.

        rivuletPanel, rivuletBox, VoFToFilm, cylinder, cylinderDripping,
        cylinderVoF and hotBoxes share one system/film/fvSolution: "alpha.*"
        and "(U|e).*" with PBiCGStab/DILU 1e-10 relTol 0; PIMPLE
        momentumPredictor yes, nOuterCorrectors 2, nCorrectors 1,
        nNonOrthogonalCorrectors 0; relaxationFactors equations ".*" 1.
        The film solvers solve alpha (the film thickness), U and e only, so
        no pressure, delta, rho or turbulence entries are written.
        """
        num = ModelsDB.getFilmNumerics()
        is_transient = GeneralDB.isTimeTransient()

        def _film_solver():
            return {'solver': 'PBiCGStab', 'preconditioner': 'DILU',
                    'tolerance': 1e-10, 'relTol': 0}

        solvers = {
            '"alpha.*"': _film_solver(),
            ('"(U|h).*"' if ModelsDB.getFilmMaterial().get('thermoType_energy') == 'sensibleEnthalpy' else '"(U|e).*"'): _film_solver(),  # T8-S5 F2: the film solves h for sensibleEnthalpy (hFinal)
        }
        from foamflow.openfoam.v13.film_laminar_models import solvers as _film_laminar_solvers  # GAP-V05-40..44
        solvers.update(_film_laminar_solvers())

        is_thermal = (ModelsDB.getFilmModel() == FilmModel.THERMAL)
            
        sol_str = num.get('solution', '')
        if sol_str.strip():
            import re
            blocks = re.findall(r'(\w+)\s*\{([^}]+)\}', sol_str)
            for var_name, content in blocks:
                var_name = var_name.strip()
                # FA-RE-011: the Film rows are named delta / U / p / T; the v13
                # film solves alpha, U and e and has no p equation (tutorials
                # multiRegion/film/cylinder/system/film/fvSolution).
                var_name = _FILM_V13_FIELD.get(var_name, var_name)
                if var_name is None:
                    continue
                content = content.strip()
                if var_name not in solvers:
                    solvers[var_name] = {}
                for line in content.split(';'):
                    line = line.strip()
                    if not line:
                        continue
                    kv = line.split(None, 1)
                    if len(kv) == 2:
                        k, v = kv
                        solvers[var_name][k.strip()] = v.strip()
                # FA-A40-16: a GAMG block stored before the fix carries a
                # preconditioner and no smoother; GAMG
                # requires `smoother` (LduMatrixSmoother.C:39).
                if (str(solvers[var_name].get('solver', '')).strip() == 'GAMG'
                        and 'smoother' not in solvers[var_name]):
                    solvers[var_name].pop('preconditioner', None)
                    solvers[var_name]['smoother'] = 'GaussSeidel'

        # SOL-011: the Numerical Conditions momentum-predictor switch reaches
        # the film block too (momentumPredictor.C:120); on (the default) is the
        # tutorials' `yes`.
        try:
            _film_mp = ('yes' if self._db.getValue(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH
                + '/useMomentumPredictor') != 'false' else 'no')
        except (LookupError, ValueError, TypeError, AttributeError):
            _film_mp = 'yes'
        algo_block = {
            'momentumPredictor': _film_mp,
            'nCorrectors': int(num.get('nCorrectors', 1)),
            'nNonOrthogonalCorrectors': int(num.get('nNonOrthogonalCorrectors', 0)),
        }
        if is_transient:
            algo_block['nOuterCorrectors'] = int(num.get('nOuterCorrectors', 2))
        # SOL-011: the other PIMPLE controls the case states (authored-or-nothing).
        for _key in ('correctPhi', 'transportPredictionFirst',
                     'transportCorrectionFinal'):
            _value = self._solutionControl(_key)
            if _value is not None:
                algo_block[_key] = _value
        from foamflow.openfoam.system.writers.fv_solution_writers import (
            read_outer_corrector_residual)
        _outer = read_outer_corrector_residual(self._db)
        if _outer:
            algo_block['outerCorrectorResidualControl'] = _outer
        # GAP-V01-3: residualControl of the film region (singleRegionConvergenceControl.C:41-60).
        from foamflow.openfoam.system.writers.fv_solution_writers import read_film_residual_control
        _film_residual = read_film_residual_control(self._db)
        if _film_residual:
            algo_block['residualControl'] = _film_residual

        # FF-0130. maxCo, maxDeltaT, rDeltaTSmoothingCoeff and
        # rDeltaTDampingCoeff used to be emitted into THIS region's block
        # whenever the global time scheme was localEuler. They are gone, with
        # the march they controlled: FvSchemes._generateFilmSchemes declines
        # localEuler for the film region and says so, so these four were
        # controls for a mode this writer does not author.
        #
        # The block that emitted them cited multicomponentFluid/
        # counterFlowFlame2DLTS -- a FLUID tutorial -- as its reference, and no
        # film case in the v13 corpus uses localEuler or carries any of these
        # keys. The fluid regions of the same case are written elsewhere and
        # still get theirs.

        _drop_film_twins(solvers); relaxationFactors = {'equations': {'".*"': 1}}
        # FF-0095: the Film dialog's Relaxation column, where stored. The
        # tutorial ".*" 1 above stays as the fallback for every row it lacks.
        for var, factor in (num.get('relaxation') or {}).items():
            var = _FILM_V13_FIELD.get(var, var)  # FA-RE-011
            if var is None:
                continue
            if var != 'e' or is_thermal:
                relaxationFactors['equations'][var] = factor
            
        algo_key = 'PIMPLE' if is_transient else 'SIMPLE'
        
        self._data = {
            'solvers': solvers,
            algo_key: algo_block,
            'relaxationFactors': relaxationFactors
        }


# FA-RE-011: Film numerics row -> the field the v13 film solves (None: no
# equation; isothermalFilm/correctAlpha.C, momentumPredictor.C, film e).
_FILM_V13_FIELD = {'delta': 'alpha', 'T': 'e', 'p': None}


class LinearSolverDefaultsProbe(FvSolution):
    """What each linear-solver group is written as when nobody authored it.

    FF-0010. The Linear Solvers dialog used to paint every group from its own
    static map, while this writer builds a physics-dependent default at each
    `_read_solver_config` call site (three branches for `p` alone). The two
    disagreed on 11 of 14 branches, 6 of them on the solver itself, so the
    dialog showed values the case never used.

    The probe runs the real `build()` and records the default each call site
    passes, so the dialog reads the same object the writer emits rather than
    a copy of it that can drift.
    """

    def __init__(self, rname: str = None):
        super().__init__(rname)
        self._group_defaults = {}

    def _read_solver_config(self, group_name: str, default_config: dict,
                            fallback_group: str = None) -> dict:
        # First call wins: `p` and `energy` are read twice (the branch builder
        # and then build()), and the first carries the physics default.
        self._group_defaults.setdefault(
            group_name, (default_config, fallback_group))
        return super()._read_solver_config(
            group_name, default_config, fallback_group)

    def groupDefaults(self) -> dict:
        """{group: config} -- the entry an UNAUTHORED group is emitted as, and
        for an authored group the base its stored fields are laid over."""
        self.build()
        out = {}
        for group, (default, fallback) in self._group_defaults.items():
            xpath = (f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}"
                     f"/linearSolvers/{group}/solver")
            try:
                authored = self._db.getValue(xpath)
            except LookupError:
                authored = None
            if authored:
                out[group] = deepcopy(default)
            else:
                # Unauthored: exactly what is emitted, including a fallback
                # group's settings (p_rgh reads p) and any post-pass edits.
                out[group] = deepcopy(super()._read_solver_config(
                    group, default, fallback))
        if self._dropsMinIterFloor():
            for cfg in out.values():
                if str(cfg.get('minIter', '')) == '1':
                    cfg.pop('minIter')
        return out

    def _dropsMinIterFloor(self) -> bool:
        """build()'s high-speed post-pass, which strips `minIter 1` from every
        emitted entry, including ones (alpha) built as a merged copy of the
        group's config and so not visible through the recorded default."""
        if self._region is None or not self._region.isFluid():
            return False
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver(self._rname)
            return (cmd is not None and cmd.solver_module == 'fluid'
                    and self._isTransonic())
        except Exception as exc:
            writer_fault('fv_solution._dropsMinIterFloor', exc); return False


_NCORR = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
          + '/multiphase/numberOfCorrectors')


_NSUB = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
         + '/multiphase/maxIterationsPerTimeStep')


def _mp_count(db, xpath, schema_default, fallback):
    """FF-0068. An authored count stands; an untouched one takes `fallback`.

    The rule the PIMPLE corrector count already follows: a stiff branch may
    carry its own default, but only for a value the user never changed.
    """
    try:
        value = db.getValue(_mp(xpath))
    except (LookupError, ValueError, TypeError):
        value = None
    if value and not _at_schema_default(value, schema_default):
        return int(value)
    return fallback

def _default_gamg_smoother(default_config):
    """The smoother a stored GAMG preconditioner gets when none is stored.

    v13's GAMG preconditioner reads `smoother` with a plain lookup, so
    `preconditioner { preconditioner GAMG; }` fataled with "keyword smoother
    is undefined in dictionary .../system/fvSolution/preconditioner"
    (Phase-7 runtime row 73f35e10f5d9244a, LinearSolversDialog momentum
    preconditioner = GAMG). The group default's own smoother wins, else
    GaussSeidel: the one v13 smoother valid for both symmetric and asymmetric
    matrices. A stored preconditionerSmoother still overrides this. Defined
    at the end of the module so no cited line above moves.
    """
    precond = default_config.get('preconditioner')
    if isinstance(precond, dict) and precond.get('smoother'):
        return precond['smoother']
    return 'GaussSeidel'

# v13 lduMatrix tables: names registered for symmetric matrices only, and the
# asymmetric counterpart of each (same factorisation, LU instead of Cholesky).
_ASYMMETRIC_COUNTERPART = {'DIC': 'DILU', 'FDIC': 'DILU',
                           'DICGaussSeidel': 'DILUGaussSeidel'}
# Linear-solver groups whose every equation is convective (U, k, epsilon,
# omega, Yi, ...), hence an asymmetric matrix.
_ASYMMETRIC_GROUPS = frozenset({'momentum', 'turbulence', 'scalar'})


def _asymmetric_safe(group_name, field, value):
    """A stored symmetric-only preconditioner/smoother, made valid for an
    asymmetric group.

    The dialog offered DIC on the momentum group until 2026-09-30, so a saved
    project can carry it, and v13 stops at the first solve: "Unknown
    asymmetric matrix preconditioner DIC. Valid: DILU GAMG diagonal none"
    (Phase-7 runtime row 97b58b0d13908862). Any other group or field is
    returned unchanged. Defined at the end of the module so no cited line
    above moves.
    """
    if group_name in _ASYMMETRIC_GROUPS and field in ('preconditioner', 'smoother'):
        return _ASYMMETRIC_COUNTERPART.get(value, value)
    return value


# v13 linear solvers that construct a preconditioner. Each looks the keyword up
# with no default (lduMatrixPreconditioner.C: lookupEntry("preconditioner",
# false, false)), so an entry that names one of them without a preconditioner
# stops the run at its first solve: "keyword preconditioner is undefined in
# dictionary .../solvers/p_rghFinal" (test_124, damBreak4phaseFineLaminar).
_PRECONDITIONED_SOLVERS = frozenset({'PCG', 'PBiCG', 'PBiCGStab'})
# Each solver's registration table (src/OpenFOAM/matrices/lduMatrix/solvers):
# PCG is symmetric-only and PBiCG asymmetric-only, so a final corrector naming
# either fixes the matrix's symmetry; PBiCGStab is in both tables.
_SOLVER_SYMMETRY = {'PCG': 'symmetric', 'PBiCG': 'asymmetric'}
# Preconditioner and smoother names by the table that registers them.
_PRECONDITIONERS = {'symmetric': frozenset({'DIC', 'FDIC', 'GAMG', 'diagonal', 'none'}),
                    'asymmetric': frozenset({'DILU', 'GAMG', 'diagonal', 'none'})}


_SMOOTHER_SYMMETRY = {'DIC': 'symmetric', 'FDIC': 'symmetric',
                      'DICGaussSeidel': 'symmetric', 'DILU': 'asymmetric',
                      'DILUGaussSeidel': 'asymmetric'}


def _preconditioner_name(precond):
    if isinstance(precond, dict):
        return precond.get('preconditioner')
    return precond


def _gamg_preconditioner(smoother, final):
    """The dict form v13 needs: the word form hands GAMGPreconditioner
    `dictionary::null`, and its GAMGSolver base reads `smoother` with a plain
    lookup. tolerance/relTol follow the final solve, as the tutorials write
    it (damBreak4phaseFineLaminar p_rghFinal); nVcycles keeps v13's 2."""
    out = {'preconditioner': 'GAMG', 'smoother': smoother}
    if final.get('tolerance') not in (None, ''):
        out['tolerance'] = final['tolerance']
    out['relTol'] = '0'
    return out


def _final_with_preconditioner(base, final, overrides):
    """A PCG/PBiCG/PBiCGStab `<field>Final` that always carries a valid
    preconditioner.

    `_final_corrector` drops the base entry's preconditioner when the final
    block changes the solver, and the final block can only store a WORD. Two
    shapes reached v13 and stopped it:
      * final solver PCG over a GAMG base, no final preconditioner stored ->
        `p_rghFinal { solver PCG; ... }` with no preconditioner at all;
      * final preconditioner GAMG -> `preconditioner GAMG;`, which v13 builds
        from `dictionary::null` and fatals on the missing smoother.
    The user's stored choice wins (expanded to the dict form for GAMG). With
    none stored, the pick is one already proven on the SAME matrix: the base
    Krylov solve's own preconditioner when the final's solver table accepts
    it, else a GAMG preconditioner on the base GAMG solve's smoother (the
    tutorial form), else DIC for a symmetric matrix, DILU for an asymmetric
    one, and GAMG/GaussSeidel -- valid in both tables -- when the symmetry is
    unknown. Defined at the end of the module so no cited line above moves.
    """
    if not isinstance(final, dict) or final.get('solver') not in _PRECONDITIONED_SOLVERS:
        return final
    if not isinstance(base, dict):
        base = {}
    overrides = overrides or {}
    base_solver = base.get('solver')
    base_smoother = base.get('smoother') if base_solver == 'GAMG' else None
    symmetry = (_SOLVER_SYMMETRY.get(final['solver'])
                or _SOLVER_SYMMETRY.get(base_solver)
                or _SMOOTHER_SYMMETRY.get(base_smoother))

    precond = final.get('preconditioner')
    if precond in (None, '', {}):
        precond = None
        carried = base.get('preconditioner') if base_solver in _PRECONDITIONED_SOLVERS else None
        name = _preconditioner_name(carried)
        if name and (symmetry is None or name in _PRECONDITIONERS[symmetry]):
            precond = deepcopy(carried)
        elif base_smoother:
            precond = 'GAMG'
        elif symmetry == 'symmetric':
            precond = 'DIC'
        elif symmetry == 'asymmetric':
            precond = 'DILU'
        else:
            precond = 'GAMG'

    if precond == 'GAMG':  # RV-X6-6 (FA-RL7-2): every GAMG preconditioner dict a
        # producer builds already carries its smoother (_gamg_preconditioner, :239, :549)
        smoother = (overrides.get('smoother') or base_smoother
                    or (base_solver in _PRECONDITIONED_SOLVERS
                        and isinstance(base.get('preconditioner'), dict)
                        and base['preconditioner'].get('preconditioner') == 'GAMG'
                        and base['preconditioner'].get('smoother'))
                    or 'GaussSeidel')
        # RV-X6-6 (FA-RL7-2): the unreachable dict arm that added a missing
        # smoother is gone; the word form is expanded to the dict v13 needs
        # (GAMGSolver reads `smoother` with a plain lookup).
        precond = _gamg_preconditioner(smoother, final)
    return _with_final_gamg_extras(dict(final, preconditioner=precond), overrides)


_final_corrector_without_preconditioner = _final_corrector


def _final_corrector(config, overrides=None):  # noqa: F811
    return _final_with_preconditioner(
        config, _final_corrector_without_preconditioner(config, overrides), overrides)


def _alpha_matrix_safe(alpha_config, mules, writer=None):
    """The phase-fraction solver block, made valid for the matrices v13 builds.

    With MULESCorr the alpha predictor is `fvmDdt(alpha) + upwind
    fvmDiv(phi, alpha)` (twoPhaseSolver alphaPredictor; multiphaseEuler
    phaseSystem::solve), an asymmetric matrix, and a stored DIC stops the
    first PIMPLE iteration with "Unknown asymmetric matrix preconditioner
    DIC. Valid: DILU GAMG diagonal none" (test_25_fluidisedBed).

    multiphaseEuler also reads `implicitPhasePressure` from the phase's
    solver dictionary (phaseSystem::implicitPhasePressure, lookupOrDefault
    false) and then solves `ddt(alpha) - laplacian(alphaDByAf, alpha)`, a
    SYMMETRIC matrix, with solverDict("alpha").optionalSubDict
    ("phasePressure"). With both on, one dictionary serves two matrix kinds,
    so the predictor keeps the top level (asymmetric-valid) and a
    `phasePressure` sub-dictionary carries the symmetric-valid counterpart.

    Every substitution is reported as a generation warning naming the entry,
    the chosen and the written name; nothing is changed silently. The
    dialog's defaults probe builds this block too and is not reported.
    Defined at the end of the module so no cited line above moves.
    """
    mules_on = _switch_on((mules or {}).get('MULESCorr'))
    ipp_on = writer is not None and _implicit_phase_pressure_on(writer)
    report = (writer is not None
              and not isinstance(writer, LinearSolverDefaultsProbe))
    out = dict(alpha_config)
    if mules_on:
        out, changes = _alpha_mapped(alpha_config, _ALPHA_ASYM_SOLVER,
                                     _ASYMMETRIC_COUNTERPART)
        if report:
            _report_alpha_changes(changes, _ALPHA_ASYM_REASON)
    if ipp_on:
        sym, changes = _alpha_mapped(alpha_config, _ALPHA_SYM_SOLVER,
                                     _SYMMETRIC_COUNTERPART)
        if mules_on:
            if sym != out:
                out['phasePressure'] = sym
                if report:
                    _report_alpha_changes(changes, _ALPHA_SYM_REASON,
                                          where='phasePressure ')
        else:
            out = sym
            if report:
                _report_alpha_changes(changes, _ALPHA_SYM_REASON)
        out = {'implicitPhasePressure': 'yes', **out}
    return out


# The inverse of _ASYMMETRIC_COUNTERPART, for the symmetric phase-pressure
# system: DILU and DILUGaussSeidel are registered for asymmetric matrices only.
_SYMMETRIC_COUNTERPART = {'DILU': 'DIC', 'DILUGaussSeidel': 'DICGaussSeidel'}
# Linear solvers registered for one matrix kind only (PCG symmetric, PBiCG
# asymmetric); PBiCGStab is registered for both.
_ALPHA_ASYM_SOLVER = {'PCG': 'PBiCGStab'}
_ALPHA_SYM_SOLVER = {'PBiCG': 'PBiCGStab'}
_ALPHA_ASYM_REASON = (
    'valid for symmetric matrices only, and the phase-fraction predictor '
    'solved under semi-implicit MULES (MULESCorr) is asymmetric in OpenFOAM v13')


_ALPHA_SYM_REASON = (
    'valid for asymmetric matrices only, and the implicit phase-pressure '
    'system (implicitPhasePressure) is symmetric in OpenFOAM v13')
IMPLICIT_PHASE_PRESSURE_XPATH = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
                                 + '/multiphase/implicitPhasePressure')


def _switch_on(value):
    return str(value or '').strip().lower() in ('yes', 'true', 'on')


def _implicit_phase_pressure_on(writer):
    """True when the case asks for it AND the solver reads it: only the
    multiphaseEuler phaseSystem looks the switch up."""
    try:
        if not _switch_on(writer._db.getValue(_mp(IMPLICIT_PHASE_PRESSURE_XPATH, getattr(writer, '_rname', None)))):
            return False
    except (LookupError, ValueError, TypeError, AttributeError):
        return False
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        return bool(is_multiphase_euler(rname=getattr(writer, '_rname', None)))
    except Exception as exc:
        writer_fault('fv_solution._implicit_phase_pressure_on', exc); logger.debug('multiphase-Euler probe failed; implicitPhasePressure '
                     'not emitted', exc_info=True)
        return False


def _alpha_mapped(config, solver_table, type_table):
    """`config` with each one-matrix-kind name replaced by its counterpart,
    and the list of (entry, chosen, written) replacements made."""
    out = dict(config)
    changes = []

    def _swap(entry, value, table):
        new = table.get(value, value)
        if new != value:
            changes.append((entry, value, new))
        return new

    if out.get('solver') is not None:
        out['solver'] = _swap('solver', out['solver'], solver_table)
    for key in ('preconditioner', 'smoother'):
        val = out.get(key)
        if isinstance(val, dict):
            val = dict(val)
            if 'smoother' in val:
                val['smoother'] = _swap(f'{key} smoother', val['smoother'],
                                        type_table)
            out[key] = val
        elif val is not None:
            out[key] = _swap(key, val, type_table)
    return out, changes


def _report_alpha_changes(changes, reason, where=''):
    from foamflow.openfoam.generation_report import GenerationReport
    for entry, chosen, written in changes:
        GenerationReport.current().warn(
            f'fvSolution "alpha.*" {where}{entry}: the chosen {chosen} is '
            f'{reason}; {written} was written instead. Choose a valid entry '
            f'under Numerical Conditions > Linear Solvers > Multiphase (alpha).')


def _addThermalStressEnergySolver(solvers, block, rname=None):
    """With thermalStress on, v13 solidDisplacement solves the solid energy
    equation (solid::thermophysicalPredictor: eEqn.solve() on thermo.he(), the
    field `e`, selected as eFinal on the final PIMPLE iteration). The
    "(D|T|DFinal|TFinal)" entry never matched `e`.

    The controls are v13's solid-region energy practice, not a copy of D's:
    coolingCylinder2D, misalignedDuct, notchedRoller, reverseBurner and
    multiphaseCoolingCylinder2D all solve e with PCG/DIC, tolerance 1e-06,
    relTol 0.1, and eFinal the same with relTol 0. The copied D entry (GAMG,
    GaussSeidel smoother) ran e to the 1000-iteration cap on every step of
    carrier test_60 with the residual not decreasing; PCG/DIC met relTol in
    2-4 iterations on the same case (and 8-13 with a heated wall). Returns
    `block` unchanged; the end-of-file wrapper of
    FvSolution._constructStructuralSolution is the caller."""
    from foamflow.coredb.structural_db import StructuralDB
    if not StructuralDB.isThermalStressEnabled(rname):
        return block
    solvers['e'] = {
        'solver': 'PCG',
        'preconditioner': 'DIC',
        'tolerance': '1e-06',
        'relTol': '0.1',
    }
    solvers['eFinal'] = dict(solvers['e'], relTol='0')
    return block


_constructStructuralSolutionForD = FvSolution._constructStructuralSolution


def _constructStructuralSolutionWithThermalStress(self):
    """FvSolution._constructStructuralSolution, plus the `e` solver that
    thermalStress needs (_addThermalStressEnergySolver). Wrapped here rather
    than edited in place so no line of the method moves: its lines are cited
    by the register and its PIMPLE assignment is pinned by a source test."""
    result = _constructStructuralSolutionForD(self)
    _addThermalStressEnergySolver(self._data['solvers'], None, getattr(self, '_rname', None))
    return result


FvSolution._constructStructuralSolution = _constructStructuralSolutionWithThermalStress


# b109. The alpha matrix kind is judged on the block that is WRITTEN, after
# every branch above has shaped it, not on the stored settings before them:
# the stationary-phase branch drops MULESCorr (so no predictor matrix is
# built and only the symmetric phase-pressure system can read the entry),
# and the rotating-MRF branch rebuilds the block (which dropped the
# implicitPhasePressure switch the user set). Defined at the end of the
# module so no cited line above moves.
_ALPHA_CONTROL_KEYS = frozenset({
    'nAlphaCorr', 'nCorrectors', 'nAlphaSubCycles', 'nSubCycles',
    'MULESCorr', 'MULESCorrRelax', 'MULES', 'nLimiterIter',
    'alphaApplyPrevCorr', 'cAlpha', 'icAlpha',
    'implicitPhasePressure', 'phasePressure',
    'vDotResidualAlpha', 'clip'})


def _alpha_block_safe(block, writer):
    """Make the written "alpha.*" block valid for the matrices v13 builds from
    it, keyed on the MULESCorr the block itself carries. Edits in place, keeps
    the key order the writer produced, and returns the block."""
    if not isinstance(block, dict):
        return block
    linear = {k: v for k, v in block.items() if k not in _ALPHA_CONTROL_KEYS}
    safe = _alpha_matrix_safe(linear, {'MULESCorr': block.get('MULESCorr')},
                              writer)
    rebuilt, placed = {}, False
    for key, value in block.items():
        if key in ('implicitPhasePressure', 'phasePressure'):
            continue
        if key in _ALPHA_CONTROL_KEYS:
            rebuilt[key] = value
        elif not placed:
            rebuilt.update(safe)
            placed = True
    if not placed:
        rebuilt.update(safe)
    block.clear()
    block.update(rebuilt)
    return block


_CLOUD_ALPHA_ENTRY = 'fvSolution "cloud:alpha.*"'
_CLOUD_ALPHA_SYM_REASON = (
    'valid for asymmetric matrices only, and the implicit MPPIC packing '
    'system without applyGravity is symmetric in OpenFOAM v13')


_CLOUD_ALPHA_ASYM_REASON = (
    'valid for symmetric matrices only, and the implicit MPPIC packing '
    'system with applyGravity is asymmetric in OpenFOAM v13')


def _cloud_alpha_matrix_kind():
    """'sym' / 'asym' for the one cloud:alpha matrix MPPIC Implicit packing
    solves (Implicit.C: d2dt2(alpha) - laplacian(tauPrimeByRhoAf, alpha),
    plus div(phiGByA, alpha) when applyGravity), None when no cloud:alpha
    matrix is solved (explicit or no packing) or the clouds disagree."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
        props = DPMModelManager.properties()
        if (props.particleType != DPMParticleType.DENSE
                or props.denseCollisionModel != 'mppic'
                or str(props.dense.packingModel).strip().lower() != 'implicit'):
            return None
        kinds = {('asym' if str((c.physical_properties or {}).get(
            'applyGravity', 'false')).strip().lower() in ('true', 'yes', 'on')
            else 'sym') for c in props.clouds}
    except Exception as exc:
        writer_fault('fv_solution._cloud_alpha_matrix_kind', exc); logger.debug('cloud:alpha matrix-kind probe failed', exc_info=True)
        return None
    return kinds.pop() if len(kinds) == 1 else None


def _cloud_alpha_safe(block, writer=None):
    """The "cloud:alpha.*" block, with any name registered for the other
    matrix kind replaced by its counterpart and reported."""
    kind = _cloud_alpha_matrix_kind()
    if kind is None or not isinstance(block, dict):
        return block
    if kind == 'asym':
        out, changes = _alpha_mapped(block, _ALPHA_ASYM_SOLVER,
                                     _ASYMMETRIC_COUNTERPART)
        reason = _CLOUD_ALPHA_ASYM_REASON
    else:
        out, changes = _alpha_mapped(block, _ALPHA_SYM_SOLVER,
                                     _SYMMETRIC_COUNTERPART)
        reason = _CLOUD_ALPHA_SYM_REASON
    if writer is not None and not isinstance(writer, LinearSolverDefaultsProbe):
        from foamflow.openfoam.generation_report import GenerationReport
        for entry, chosen, written in changes:
            GenerationReport.current().warn(
                f'{_CLOUD_ALPHA_ENTRY} {entry}: the chosen {chosen} is '
                f'{reason}; {written} was written instead. Choose a valid '
                f'entry under Numerical Conditions > Linear Solvers > Cloud '
                f'Volume Fraction (cloud:alpha).')
    return out


# b116. The stationary-phase probe the "alpha.*" strip above keys on: the raw
# phaseProperties override names a *StationaryPhaseModel. Shared with the
# Linear Solvers dialog so its alpha offer follows the block the writer
# emits. A bed authored through the structural pair option keeps the user's
# MULES choice: v13 solves MULESCorr over the moving phases with a stationary
# phase present (phaseSystemSolve.C), and the bed tutorial run with MULESCorr
# yes completes. Defined at the end of the module so no cited line above moves.
def _stationary_phase_present(db, raw_xpath, rname):
    try:
        return bool(db.exists(raw_xpath)
                    and 'StationaryPhaseModel' in (db.getValue(raw_xpath) or ''))
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('stationary-phase probe failed for %s', rname, exc_info=True)
        return False


def stationary_phase_drops_mules(rname):
    """True when the writer's stationary-phase branch strips MULESCorr from
    region `rname`'s "alpha.*" block (multiphaseEuler with a stationary
    phase), so no asymmetric alpha predictor is solved there."""
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        if not is_multiphase_euler(rname=rname):
            return False
        from foamflow.coredb.coredb import CoreDB
        from foamflow.coredb.region_db import RegionDB
        xp = (RegionDB.getXPath(rname)
              + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties')
        return _stationary_phase_present(CoreDB(), xp, rname)
    except Exception as exc:
        writer_fault('fv_solution.stationary_phase_drops_mules', exc); logger.debug('stationary-phase MULES probe failed', exc_info=True)
        return False


# b118. Each MPPIC Implicit packing model solves its OWN alpha matrix, named
# "<cloudName>:alpha" (Implicit.C: alpha_ is constructed as
# owner().name() + ":alpha" and solved with alphaEqn.solve(), i.e.
# solverDict("<cloudName>:alpha")). A single legacy cloud is written as
# constant/cloudProperties and is therefore named `cloud`, so "cloud:alpha.*"
# matches. Two or more legacy clouds are named by the user and constant/clouds
# lists them; "cloud:alpha.*" matches none of them and the solve stops with
# "keyword <name>:alpha is undefined". Defined at the end of the module so no
# cited line above moves.
def _legacy_cloud_names():
    try:
        from foamflow.base.model.DPM_model import DPMModelManager
        props = DPMModelManager.properties()
        return [str(c.name) for c in (props.clouds or [])
                if getattr(c, 'framework', '') != 'v13Lagrangian']
    except Exception as exc:
        writer_fault('fv_solution._legacy_cloud_names', exc); logger.debug('legacy cloud-name probe failed', exc_info=True)
        return []


def _cloud_alpha_key():
    """The fvSolution key that names every dense cloud's alpha solve."""
    names = _legacy_cloud_names()
    if len(names) > 1:
        return '"(' + '|'.join(names) + '):alpha.*"'
    return '"cloud:alpha.*"'


def _cloud_matrix_kind_of(cloud):
    """'sym' / 'asym' for ONE cloud's packing matrix, None when it solves none."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
        props = DPMModelManager.properties()
        if (props.particleType != DPMParticleType.DENSE
                or props.denseCollisionModel != 'mppic'
                or str(props.dense.packingModel).strip().lower() != 'implicit'):
            return None
    except Exception as exc:
        writer_fault('fv_solution._cloud_matrix_kind_of', exc); logger.debug('cloud alpha matrix-kind probe failed', exc_info=True)
        return None
    return ('asym' if str((cloud.physical_properties or {}).get(
        'applyGravity', 'false')).strip().lower() in ('true', 'yes', 'on') else 'sym')


def _cloud_alpha_solvers(block, writer=None):
    """{key: block} for the dense clouds' alpha solves.

    One cloud: the "cloud:alpha.*" block, unchanged. Two or more: one
    "<name>:alpha.*" block per cloud, each judged on that cloud's own matrix
    kind, so clouds that differ on applyGravity each get a valid name."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager
        clouds = [c for c in (DPMModelManager.properties().clouds or [])
                  if getattr(c, 'framework', '') != 'v13Lagrangian']
    except Exception as exc:
        writer_fault('fv_solution._cloud_alpha_solvers', exc); clouds = []
    if len(clouds) < 2:
        return {'"cloud:alpha.*"': _cloud_alpha_safe(block, writer)}
    out = {}
    for cloud in clouds:
        kind = _cloud_matrix_kind_of(cloud)
        entry = f'"{cloud.name}:alpha.*"'
        if kind is None or not isinstance(block, dict):
            out[entry] = deepcopy(block)
            continue
        if kind == 'asym':
            mapped, changes = _alpha_mapped(block, _ALPHA_ASYM_SOLVER, _ASYMMETRIC_COUNTERPART)
            reason = _CLOUD_ALPHA_ASYM_REASON
        else:
            mapped, changes = _alpha_mapped(block, _ALPHA_SYM_SOLVER, _SYMMETRIC_COUNTERPART)
            reason = _CLOUD_ALPHA_SYM_REASON
        if writer is not None and not isinstance(writer, LinearSolverDefaultsProbe):
            from foamflow.openfoam.generation_report import GenerationReport
            for key, chosen, written in changes:
                GenerationReport.current().warn(
                    f'fvSolution {entry} {key}: the chosen {chosen} is '
                    f'{reason}; {written} was written instead. Choose a valid '
                    f'entry under Numerical Conditions > Linear Solvers > Cloud '
                    f'Volume Fraction (cloud:alpha).')
        out[entry] = mapped
    return out


def linear_solver_matrix_kinds():
    """{group: 'symmetric' | 'asymmetric'} for the Linear Solvers groups
    whose matrix kind this case decides; a group left out is unknown or mixed.

    Read by the Linear Solvers dialog so it offers only the names v13
    registers for that kind (Phase-7 runtime ledger, 2026-10-13: p_rgh PBiCG
    "Unknown symmetric matrix solver PBiCG" on damBreakLaminar, p PCG
    "Unknown asymmetric matrix solver PCG" on transonic simplifiedSiwek,
    energy DIC "Unknown asymmetric matrix preconditioner DIC" on aachenBomb).
      * p, p_rgh: `transonic yes` (this writer emits it from _transonicPressure())
        makes the pressure matrix asymmetric in V13_TRANSONIC_PRESSURE_MODULES only (end of file).
        Otherwise p_rgh is symmetric, and p is symmetric in the modules
        _constructSolversP() already treats as symmetric.
      * energy: the group is written into every region; a fluid region's
        h/e equation is convective (asymmetric), a solid's a Laplacian
        (symmetric), so a case with both is left out.
    """
    kinds = {}
    try:
        db = CoreDBReader()
        from .region_linear_solvers import asked_regions; rnames = asked_regions(db)  # GW.7 n1: one region when asked for it
        props = [db.getRegionProperties(r) for r in rnames]
        fluids = [r for r, p in zip(rnames, props) if p.isFluid()]
        solids = [r for r, p in zip(rnames, props) if p.isSolid()]
        if fluids and not solids:
            kinds['energy'] = 'asymmetric'
        elif solids and not fluids:
            kinds['energy'] = 'symmetric'
        if not fluids or is_density_based():
            return kinds
        probe = FvSolution(fluids[0])
        if probe._transonicPressure():
            kinds['p'] = kinds['p_rgh'] = 'asymmetric'
            return kinds
        kinds['p_rgh'] = 'symmetric'
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver(fluids[0])
        if cmd is not None and (cmd.solver_module in _SYMMETRIC_P_MODULES
                                or cmd.physics_family in _SYMMETRIC_P_FAMILIES):
            kinds['p'] = 'symmetric'
    except Exception as exc:
        writer_fault('fv_solution.linear_solver_matrix_kinds', exc); logger.debug('linear-solver matrix-kind probe failed', exc_info=True)
    return kinds


# The modules and families _constructSolversP() treats as solving a symmetric
# p matrix when not transonic.
_SYMMETRIC_P_MODULES = frozenset({'incompressibleFluid', 'isothermalFluid',
                                  'XiFluid', 'multicomponentFluid', 'fluid'})


_SYMMETRIC_P_FAMILIES = frozenset({'isothermal_film_standalone',
                                   'isothermal_film_coupled'})


def _final_with_smoother(base, final):
    """A smoothSolver/GAMG `<field>Final` always carries a smoother.

    v13's lduMatrix::smoother::getName looks `smoother` up with no default,
    and `_final_corrector` drops the base entry's smoother when the final
    block changes the solver, while the dialog's final smoother may be left
    blank: `p_rghFinal { solver smoothSolver; }` stopped v13 with "keyword
    smoother is undefined" (Phase-7 runtime ledger, test_124
    damBreak4phaseFineLaminar). The base solve's own smoother is on the SAME
    matrix, so it is carried; else its GAMG preconditioner's; else
    GaussSeidel, which both v13 smoother tables register."""
    if (not isinstance(final, dict) or final.get('solver') not in ('smoothSolver', 'GAMG')
            or final.get('smoother')):
        return final
    base = base if isinstance(base, dict) else {}
    precond = base.get('preconditioner')
    smoother = (base.get('smoother') if base.get('solver') in ('smoothSolver', 'GAMG') else None) \
        or (precond.get('smoother') if isinstance(precond, dict) else None) \
        or 'GaussSeidel'
    return dict(final, smoother=smoother)


_final_corrector_without_smoother = _final_corrector


def _final_corrector(config, overrides=None):  # noqa: F811
    return _final_with_smoother(
        config, _final_corrector_without_smoother(config, overrides))


def _with_agglomeration_levels(config):
    """v13's dummy GAMG agglomeration reads `nLevels` with a plain lookup
    (dummyAgglomeration.C), and the dialog offers `dummy` with no level
    count: "keyword nLevels is undefined" (Phase-7 runtime ledger,
    test_60_hotRadiationRoom, p and momentum). One level is written when
    none is stored; dummy agglomerates nothing, so every level repeats the
    fine one and one is the cheapest count it accepts."""
    if isinstance(config, dict) and config.get('agglomerator') == 'dummy':
        config.setdefault('nLevels', '1')
    return config


# A TRANSONIC pressure equation is asymmetric (see _constructSolversP), and a
# buoyant transonic case solves p_rgh: v13 multicomponentFluid on
# simplifiedSiwek reports "Solving for p_rgh". The p_rgh default above is
# PCG with a GAMG/DIC preconditioner, symmetric-only on both counts, so a
# transonic case with no stored pressure solve stopped at its first p_rgh
# solve ("Unknown asymmetric matrix solver PCG"). The transonic default is
# the v13 simplifiedSiwek tutorial's own pressure solve: GAMG with
# GaussSeidel, which both v13 smoother tables register.
_TRANSONIC_P_RGH_DEFAULT = {
    'solver': 'GAMG',
    'smoother': 'GaussSeidel',
    'tolerance': '1e-06',
    'relTol': '0.01',
}
_read_solver_config_any_kind = FvSolution._read_solver_config


def _read_solver_config_kind_safe(self, group_name, default_config,
                                  fallback_group=None):
    if group_name == 'p_rgh' and self._transonicPressure():
        default_config = dict(_TRANSONIC_P_RGH_DEFAULT)
    return _read_solver_config_any_kind(self, group_name, default_config,
                                        fallback_group)


FvSolution._read_solver_config = _read_solver_config_kind_safe


# FF-0158 addendum (2026-10-14). Names a project saved before 3d2950ab can
# hold that v13 refuses for the matrix the group solves, and a Krylov solve
# stored with no preconditioner. lduMatrix tables as listed in the dialog:
# smoother `none` is registered in neither smoother table, PBiCCCG is a
# coupled LduMatrix solver only, `diagonal` is selected by lduMatrix::solver
# ::New only for a diagonal matrix (the dialog offers it on rho and shock),
# and PCG/PBiCG/PBiCGStab look `preconditioner` up with no default.
_LEGACY_SOLVER_NAMES = {'PBiCCCG': 'PBiCGStab'}
_LEGACY_SMOOTHER_NAMES = {'none': 'GaussSeidel'}
_DIAGONAL_SOLVER_GROUPS = frozenset({'rho', 'shock'})
# Groups whose matrix kind does not depend on the case. alpha: the MULESCorr
# predictor is convective; the implicit phase-pressure system is symmetric,
# and _alpha_block_safe maps DILU to DIC for it.
_GROUP_MATRIX_KIND = {'alpha': 'asymmetric', 'momentum': 'asymmetric',
                      'age': 'asymmetric', 'pcorr': 'symmetric',
                      'cellDisplacement': 'symmetric', 'cellMotion': 'symmetric',
                      'Phi': 'symmetric', 'turbulence': 'asymmetric',
                      'scalar': 'asymmetric', 'alphaDiffusion': 'symmetric', 'D': 'symmetric'}


def krylov_default_preconditioner(group_name, solver):
    """The preconditioner a PCG/PBiCG/PBiCGStab solve gets when none is
    chosen: DILU on an asymmetric matrix, DIC on a symmetric one (the v13
    tutorials' pairs, e.g. alpha.* PBiCGStab/DILU in 9 tutorials), and a GAMG
    preconditioner on GaussSeidel, valid in both tables, when the kind is
    not known. PCG and PBiCG fix the kind themselves."""
    kind = _SOLVER_SYMMETRY.get(solver) or _GROUP_MATRIX_KIND.get(group_name)
    if kind == 'asymmetric':
        return 'DILU'
    if kind == 'symmetric':
        return 'DIC'
    return {'preconditioner': 'GAMG', 'smoother': 'GaussSeidel'}


def _stored_solver_group(db, group_name, fallback_group):
    for group in (group_name, fallback_group):
        if not group:
            continue
        xpath = f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/{group}"
        try:
            solver = db.getValue(f"{xpath}/solver")
        except LookupError:
            solver = None
        if solver:
            return xpath, solver
    return None, None


def _report_legacy(self, entry, chosen, written):
    if isinstance(self, LinearSolverDefaultsProbe):
        return
    try:
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(
            f'fvSolution {entry}: the saved {chosen} is refused by OpenFOAM v13 '
            f'here; {written} was written instead. Choose a valid entry under '
            f'Numerical Conditions > Linear Solvers.')
    except Exception:
        logger.debug('legacy linear-solver report failed', exc_info=True)


_read_solver_config_before_legacy = FvSolution._read_solver_config


def _read_solver_config_legacy_safe(self, group_name, default_config,
                                    fallback_group=None):
    xpath, stored = _stored_solver_group(self._db, group_name, fallback_group)
    if stored == 'diagonal' and group_name not in _DIAGONAL_SOLVER_GROUPS:
        _report_legacy(self, f'{group_name} solver', 'diagonal', 'the default solve')
        if group_name == 'p_rgh' and self._transonicPressure():
            default_config = _TRANSONIC_P_RGH_DEFAULT
        return deepcopy(default_config)
    config = _read_solver_config_before_legacy(self, group_name, default_config,
                                               fallback_group)
    if stored is None or not isinstance(config, dict):
        return config
    solver = config.get('solver')
    if solver in _LEGACY_SOLVER_NAMES and not _is_coupled_choice(group_name, solver):
        config['solver'] = _LEGACY_SOLVER_NAMES[solver]
        _report_legacy(self, f'{group_name} solver', solver, config['solver'])
    if config.get('smoother') in _LEGACY_SMOOTHER_NAMES:
        _report_legacy(self, f'{group_name} smoother', config['smoother'], 'GaussSeidel')
        config['smoother'] = _LEGACY_SMOOTHER_NAMES[config['smoother']]
    precond = config.get('preconditioner')
    if isinstance(precond, dict) and precond.get('smoother') in _LEGACY_SMOOTHER_NAMES:
        config['preconditioner'] = dict(precond, smoother='GaussSeidel')
    if config['solver'] in _PRECONDITIONED_SOLVERS:
        try:
            stored_precond = self._db.getValue(f"{xpath}/preconditioner")
        except LookupError:
            stored_precond = None
        if not stored_precond and (not precond
                                   or config['solver'] != default_config.get('solver')):
            config['preconditioner'] = krylov_default_preconditioner(
                group_name, config['solver'])
    return config


FvSolution._read_solver_config = _read_solver_config_legacy_safe

_finalOverrides_before_legacy = FvSolution._finalOverrides


def _finalOverrides_legacy_safe(self, group_name, fallback_group=None):
    out = _finalOverrides_before_legacy(self, group_name, fallback_group)
    if out.get('solver') == 'diagonal' and group_name not in _DIAGONAL_SOLVER_GROUPS:
        out.pop('solver')
    if out.get('solver') in _LEGACY_SOLVER_NAMES and not _is_coupled_choice(group_name, out['solver']):
        out['solver'] = _LEGACY_SOLVER_NAMES[out['solver']]
    if out.get('smoother') in _LEGACY_SMOOTHER_NAMES:
        out['smoother'] = _LEGACY_SMOOTHER_NAMES[out['smoother']]
    return out


FvSolution._finalOverrides = _finalOverrides_legacy_safe


# PBiCG solves with the TRANSPOSE preconditioner (PBiCG.C calls
# preconPtr->preconditionT), and v13's GAMGPreconditioner implements only
# precondition(): its preconditionT is the lduMatrix::preconditioner base
# "Not implemented" fatal (Phase-7 re-drive 2026-10-17, simplifiedSiwek
# p/p_rgh Final PBiCG over a GAMG base). Of the asymmetric table (DILU GAMG
# diagonal none) only DILU, diagonal and none implement preconditionT, so a
# PBiCG block never carries GAMG. PBiCGStab uses precondition() alone.
def _pbicg_no_gamg(config, report=None):
    if not isinstance(config, dict) or config.get('solver') != 'PBiCG':
        return config
    if _preconditioner_name(config.get('preconditioner')) != 'GAMG':
        return config
    if report is not None:
        report('GAMG', 'DILU')
    return dict(config, preconditioner='DILU')


_final_corrector_before_pbicg = _final_corrector


def _final_corrector(config, overrides=None):  # noqa: F811
    return _pbicg_no_gamg(_final_corrector_before_pbicg(config, overrides))


_read_solver_config_before_pbicg = FvSolution._read_solver_config


def _read_solver_config_pbicg_safe(self, group_name, default_config,
                                   fallback_group=None):
    config = _read_solver_config_before_pbicg(self, group_name, default_config,
                                              fallback_group)
    return _pbicg_no_gamg(
        config, lambda chosen, written: _report_legacy(
            self, f'{group_name} preconditioner', chosen, written))


FvSolution._read_solver_config = _read_solver_config_pbicg_safe


_REGEX_CHARS = set('*?|()[]^$+{}\\')


def _drop_shadowed_defaults(bucket_dict, key, user_keys):
    """Remove the writer's exact keys a quoted pattern `key` fully matches."""
    import re
    if not (len(key) >= 2 and key[0] == '"' and key[-1] == '"'):
        return
    try:
        pattern = re.compile(key[1:-1])
    except re.error:
        return
    for existing in list(bucket_dict):
        if existing.startswith('"') or existing in user_keys:
            continue
        if pattern.fullmatch(existing):
            bucket_dict.pop(existing)


def _relaxation_key(field: str, final: bool = False) -> str:
    """fvSolution key for a Relaxation Overrides row.

    A regex field (".*", "ILambda.*", "(U|k)") must be written as a quoted
    keyType: `.* 1;` is not a word OpenFOAM's tokeniser can read (a token that
    starts with '.' is read as a number) and foamRun aborts parsing fvSolution
    (LWB-013). The Final twin goes INSIDE the quotes (`".*Final"`), never after
    them. Quotes the user typed are accepted and normalised. A plain field name
    (U, alpha.water, h.gas) stays a bare word.
    """
    name = str(field).strip()
    quoted = len(name) >= 2 and name[0] == '"' and name[-1] == '"'
    if quoted:
        name = name[1:-1]
    if final:
        name = name + 'Final'
    if quoted or any(c in _REGEX_CHARS for c in name) or name.startswith('.'):
        return f'"{name}"'
    return name


# LWB-033 / GG-219. A moving mesh with non-conformal couples solves a Laplacian
# for `MeshPhi` every time the mesh conforms (fvMeshStitcher.C:1687 ->
# moving_fvMeshStitcher.C:540-568, `MeshPhiEqn.solve()`), so fvSolution must
# carry a `MeshPhi` solver or foamRun aborts "keyword MeshPhi is undefined".
# The writer never emitted one. The NCC couples are often created at run time
# (createNonConformalCouples), so the writer cannot see them; the evidence it
# does have is a dynamic mesh (the `correctMeshPhi` fallback below is written
# only then) together with a flux-correction request. An unused solver entry is
# never read, so the block is inert on a mesh without couples. Values are the
# ones every v13 tutorial that ships the entry uses (mixerVessel, propeller,
# mixerVessel2D): smoothSolver symGaussSeidel, tolerance 1e-2, relTol 0.
MESH_PHI_SOLVER = {
    'solver': 'smoothSolver',
    'smoother': 'symGaussSeidel',
    'tolerance': '1e-2',
    'relTol': '0',
}


def _yes(value) -> bool:
    return str(value).strip().lower() in ('yes', 'on', 'true', '1')


def _with_mesh_phi(data):
    if not isinstance(data, dict):
        return data
    solvers = data.get('solvers')
    algo = data.get('PIMPLE') or data.get('SIMPLE')
    if not isinstance(solvers, dict) or not isinstance(algo, dict):
        return data
    if 'correctMeshPhi' not in algo:
        return data  # not a dynamic-mesh case
    if not (_yes(algo.get('correctPhi')) or _yes(algo.get('correctMeshPhi'))):
        return data
    if 'MeshPhi' not in solvers and '"MeshPhi.*"' not in solvers:
        solvers['MeshPhi'] = dict(MESH_PHI_SOLVER)
    return data


_build_before_mesh_phi = FvSolution.build


def _build_mesh_phi_safe(self):
    result = _build_before_mesh_phi(self)
    try:
        _with_mesh_phi(self._data)
    except Exception as exc:
        writer_fault('fv_solution._build_mesh_phi_safe', exc, dropped=True); logger.debug('MeshPhi solver entry skipped', exc_info=True)
    return result


FvSolution.build = _build_mesh_phi_safe


# LWB-028 / LWB-049 / GG-005 / GG-006 / GG-040 / GG-182 / GG-339 / GG-429.
# `minIter 1` was a writer literal in every group default, so it was emitted on
# every solve the case never authored AND survived a user clearing the field
# (the cleared field is simply not stored, and the deepcopy of the default
# kept the literal). v13 reads `minIter` with a default of 0
# (lduMatrixSolver.C:161) and no tutorial group the GUI maps states it, so the
# key is now written only when the case stores one for the group (or for the
# fallback group it reads, p for p_rgh).
_read_solver_config_before_min_iter = FvSolution._read_solver_config


def _authored_leaf(db, group_name, fallback_group, leaf):
    for group in (group_name, fallback_group):
        if not group:
            continue
        xpath = f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/{group}"
        try:
            solver = db.getValue(f"{xpath}/solver")
        except (LookupError, ValueError, TypeError):
            solver = None
        if not solver:
            continue
        try:
            value = db.getValue(f"{xpath}/{leaf}")
        except (LookupError, ValueError, TypeError):
            value = None
        return value if value not in (None, '') else None
    return None


_AUTHORED_MIN_ITER = []   # FA-A13-1: the solver configs whose minIter the case itself stores (held, so ids stay unique)
# FF-0957: they stay plain dicts; PyFoam FoamFileGenerator writes only an exact dict ("Unhandled type")


def _read_solver_config_min_iter_safe(self, group_name, default_config,
                                      fallback_group=None):
    config = _read_solver_config_before_min_iter(self, group_name, default_config,
                                                 fallback_group)
    if not isinstance(config, dict) or 'minIter' not in config:
        return config
    if _authored_leaf(self._db, group_name, fallback_group, 'minIter') is not None:
        return (_AUTHORED_MIN_ITER.append(config := dict(config)), config)[1]   # FF-0957 plain dict
    # FA-A13-1: an empty group inherits the momentum / shock settings, authored minIter included
    if any(c is default_config for c in _AUTHORED_MIN_ITER) and config is default_config:
        return config
    config = dict(config)
    config.pop('minIter', None)
    return config


FvSolution._read_solver_config = _read_solver_config_min_iter_safe


# LWB-041 / LWB-052 / LWB-063 / LWB-098 / WB-002 / WB-065 / WB-093 / WB-214 /
# WB-215 / WB-251 / GG-034 / GG-321: residualControl could not be switched off.
# The Numerical Conditions page now stores 0 for a criterion the user cleared
# or for every criterion when the Convergence Criteria group is unticked; a 0
# tolerance can never be met (singleRegionConvergenceControl.C reads it as an
# absolute residual), so it states nothing and is not written. An emptied
# block is dropped, which is what the tutorials that run several outer
# correctors without early exit ship.
#
# LWB-037 / WB-154: the energy criterion was always keyed `h`; a case that
# solves e (sensibleInternalEnergy) then had no energy criterion at all.
#
# R2 (t003-t011): relaxationFactors.equations.scalar/scalarFinal and the
# residualControl `scalar` entry were written for every case. They name the
# user-defined-scalar equation, so they are written only when the case has one.
def _is_zero(value) -> bool:
    if isinstance(value, dict):
        value = value.get('tolerance')
    try:
        return float(str(value).strip()) == 0.0
    except (TypeError, ValueError):
        return False


def _energy_is_internal(rname) -> bool:
    try:
        from foamflow.openfoam.constant import thermophysical_properties as _tp
        data = _tp._constructFluid(rname or '')
        energy = (data.get('thermoType') or {}).get('energy', '')
        from foamflow.openfoam.v13.absolute_energy import is_internal  # GAP-V02-11
        return is_internal(energy)
    except Exception as exc:
        writer_fault('fv_solution._energy_is_internal', exc); logger.debug('energy form probe failed; keeping h', exc_info=True)
        return False


def _has_user_scalars(db) -> bool:
    try:
        return bool(db.getUserDefinedScalars())
    except Exception as exc:
        writer_fault('fv_solution._has_user_scalars', exc); return True


def _tidy_controls(writer):
    data = writer._data
    if not isinstance(data, dict):
        return
    _with_radiation_intensity_control(writer, data)  # GG-033
    _with_s_final_push_controls(writer, data)  # GG-214/GG-313/GG-325
    has_scalars = _has_user_scalars(writer._db)
    for algo_key in ('PIMPLE', 'SIMPLE'):
        algo = data.get(algo_key)
        if not isinstance(algo, dict):
            continue
        rc = algo.get('residualControl')
        if not isinstance(rc, dict):
            continue
        for key in [k for k, v in rc.items() if _is_zero(v)]:
            rc.pop(key)
        if not has_scalars:
            rc.pop('scalar', None)
        if 'h' in rc and 'e' not in rc and _energy_is_internal(writer._rname):
            rc['e'] = rc.pop('h')
        if not rc:
            algo.pop('residualControl')
    rf = data.get('relaxationFactors')
    if not has_scalars and isinstance(rf, dict) and isinstance(rf.get('equations'), dict):
        rf['equations'].pop('scalar', None)
        rf['equations'].pop('scalarFinal', None)
    # GG-818: a 0 factor relaxes nothing (fvMatrix.C:605 returns on alpha <= 0)
    # and no tutorial writes one; the page now accepts 0 for these two.
    if isinstance(rf, dict) and isinstance(rf.get('equations'), dict):
        for name in ('scalar', 'scalarFinal'):
            if name in rf['equations'] and _is_zero(rf['equations'][name]):
                rf['equations'].pop(name)
    if has_scalars and isinstance(rf, dict):  # GG-333 / WB-115
        from foamflow.openfoam.system.scalar_transport import apply_to_relaxation
        _before = dict(rf.get('equations') or {}); apply_to_relaxation(writer._db, rf); _userRelaxationRowsWin(writer, rf, _before)  # FF-0975
    _drop_unsolved_field_controls(writer, data)


# WB-151 / WB-282 / WB-283 / WB-290 / WB-295 / WB-296: residualControl and
# relaxationFactors named fields the case never solves; the tutorials
# (pitzDailySteady, rotorDisk, simpleRushtonMRF/NCC, turbineSiting,
# windAroundBuildings, wingMotion2D_steady) name only what is solved. Only the
# groups that cannot exist are dropped: "alpha.*" with multiphase off; h/e with
# energy off in a single-phase, species-free fluid region; rho for an
# isothermal incompressible single-phase case (incompressibleFluid). p and
# p_rgh are left alone: the writer emits both on purpose.
_ENERGY_CONTROL_KEYS = ('h', 'e', '"h(|\\..*)"', '"e(|\\..*)"')


def _drop_unsolved_field_controls(writer, data):
    region = getattr(writer, '_region', None)
    if region is None or not region.isFluid():
        return
    db = writer._db
    if RegionDB.isMultiphaseRegion(writer._rname or '', db):
        return
    rname = getattr(writer, '_rname', None)
    if rname is not None and ModelsDB.isFilmRegion(rname, db=db):
        return  # RV-X6-2: a film region solves "alpha.*" (film thickness) with multiphase off
    solvers = data.get('solvers')
    if isinstance(solvers, dict):
        solvers.pop('"alpha.*"', None)  # FA-RG3-11: no alpha equation without multiphase
    no_energy = not __import__('foamflow.openfoam.v13.solved_equations', fromlist=['x']).solves_energy(db)  # T8-S2 D5: the same rule as fvSchemes
    no_rho = no_energy and not GeneralDB.isCompressible()
    drop_rc = {'"alpha.*"'}
    drop_eq = set()
    drop_fields = set()
    if no_energy:
        drop_rc.update(_ENERGY_CONTROL_KEYS)
        drop_eq.update(_ENERGY_CONTROL_KEYS)
    if no_rho:
        drop_rc.add('rho')
        drop_fields.add('rho')
    for algo_key in ('PIMPLE', 'SIMPLE'):
        algo = data.get(algo_key)
        rc = algo.get('residualControl') if isinstance(algo, dict) else None
        if isinstance(rc, dict):
            for key in drop_rc:
                rc.pop(key, None)
            if not rc:
                algo.pop('residualControl')
    rf = data.get('relaxationFactors')
    if not isinstance(rf, dict):
        return
    for part, names in (('equations', drop_eq), ('fields', drop_fields)):
        block = rf.get(part)
        if not isinstance(block, dict):
            continue
        for name in names:
            block.pop(name, None)
            block.pop(name[:-1] + 'Final"' if name.endswith('"') else name + 'Final', None)


_build_before_tidy_controls = FvSolution.build


def _build_tidy_controls(self):
    result = _build_before_tidy_controls(self)
    try:
        _tidy_controls(self)
    except Exception as exc:
        writer_fault('fv_solution._build_tidy_controls', exc, dropped=True); logger.debug('residualControl tidy skipped', exc_info=True)
    return result


FvSolution.build = _build_tidy_controls


# --- Solver-group rules applied by FvSolution.build() before finalize:
# WB-018 and the PBE f/kappa group (GG-891 family, GG-953/954). ---------------
#
# WB-018: a solid region's energy matrix is symmetric, but the `energy` group
# is shared with the fluid regions and carried DILU, so foamMultiRun stopped
# with "Unknown symmetric matrix preconditioner DILU". v13 registers DILU,
# DILUGaussSeidel and PBiCG for asymmetric matrices only
# (DILUPreconditioner.C:35, DILUSmoother.C:35, DILUGaussSeidelSmoother.C:35,
# PBiCG.C:34); PBiCGStab and GaussSeidel are in both tables.
_SYMMETRIC_COUNTERPART = {'DILU': 'DIC', 'DILUGaussSeidel': 'DICGaussSeidel'}
_SYMMETRIC_SOLVER = {'PBiCG': 'PCG'}
_ENERGY_KEYS = (r'"h(|\..*)"', r'"h(|\..*)Final"', r'"e(|\..*)"', r'"e(|\..*)Final"',
                'h', 'hFinal', 'e', 'eFinal')


def _symmetric_entry(entry, key, changes):
    if not isinstance(entry, dict):
        return
    for leaf, table in (('solver', _SYMMETRIC_SOLVER), ('preconditioner', _SYMMETRIC_COUNTERPART),
                        ('smoother', _SYMMETRIC_COUNTERPART)):
        value = entry.get(leaf)
        if isinstance(value, dict):
            _symmetric_entry(value, key, changes)
        elif isinstance(value, str) and value in table:
            entry[leaf] = table[value]
            changes.append(f'{key} {leaf} {value} -> {table[value]}')


def _symmetric_energy_solvers(solvers) -> list:
    """Make a solid region's energy entries valid for a symmetric matrix;
    returns the substitutions made."""
    changes = []
    if not isinstance(solvers, dict):
        return changes
    for key in _ENERGY_KEYS:
        if key in solvers:
            solvers[key] = deepcopy(solvers[key])
            _symmetric_entry(solvers[key], key, changes)
    return changes


# titaniaSynthesis / titaniaSynthesisSurface fvSolution solve the population
# balance size-group and shape fields with one group:
#     "(Yi|f|kappa).*" { PBiCGStab; DILU; tolerance 1e-7; relTol 0; minIter 1; }
# Yi is already in the momentum group, so the f/kappa part is written here; it
# also covers kappaDefault.<phase>, which no entry matched (GG-953/954).
PBE_SOLVER_KEY = r'"(f|kappa).*"'
PBE_SOLVER = {'solver': 'PBiCGStab', 'preconditioner': 'DILU',
              'tolerance': '1e-7', 'relTol': '0', 'minIter': '1'}


def _with_pbe_solver_group(solvers, needed: bool):
    if not isinstance(solvers, dict) or not needed:
        return solvers
    solvers.pop(r'"f.*"', None)
    solvers[PBE_SOLVER_KEY] = dict(PBE_SOLVER)
    return solvers


def _kappa_default_seeded(writer) -> bool:
    try:
        from foamflow.coredb.initialization_db import InitializationDB
        region = writer._rname or ''
        return any(str(k).startswith('kappaDefault.')
                   for k in InitializationDB.getScalarFields(region, None))
    except Exception as exc:
        writer_fault('fv_solution._kappa_default_seeded', exc); return False


# --- LWB-020 / GG-358 / GG-441 turbulence linear-solver group. --------------
#
# k/epsilon/omega/nuTilda/R/Theta were written under the momentum regex, so
# prism's "(k|epsilon).*" 1e-8 against U 1e-5 (and nacaAirfoil's 1e-10 against
# 1e-9) could not be stated. An authored `turbulence` group now splits those
# names into their own entry; unauthored, the output is unchanged.
TURBULENCE_FIELDS = ('k', 'km', 'kl', 'kt', 'epsilon', 'epsilonm', 'omega', 'nuTilda',
                     'R', 'gammaInt', 'ReThetat', 'Theta', 'v2', 'f')


def _add_dynamic_lagrangian_solvers(solvers):
    """MOD-008: flm and fmm get the momentum linear-solver settings, only when
    the dynamicLagrangian LES model is selected (dynamicLagrangian.C:186-217
    solves both with ddt/div equations)."""
    try:
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        if TurbulenceModelsDB.getModelKey() != 'dynamicLagrangian':
            return
    except (LookupError, ValueError, TypeError, AttributeError):
        return
    for key, value in list(solvers.items()):
        split = _split_momentum_key(key)
        if split is None:
            continue
        final = split[1].endswith('Final"')
        solvers['"(flm|fmm)Final"' if final else '"(flm|fmm)"'] = dict(value)


def _turbulence_authored(db, group='turbulence') -> bool:
    try:
        return bool(db.getValue(
            f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/{group}/solver'))
    except (LookupError, ValueError, TypeError):
        return False


def _split_momentum_key(key):
    """The momentum regex key, split into (names, suffix); None for any other key."""
    if not (key.startswith('"(U|') and ')(|\\..*)' in key):
        return None
    inner, _, rest = key[2:].partition(')(')
    return inner.split('|'), '(' + rest


def _with_turbulence_group(solvers, turbulence, turbulence_final,
                           fields=TURBULENCE_FIELDS):
    if not isinstance(solvers, dict):
        return solvers
    out = {}
    for key, value in solvers.items():
        split = _split_momentum_key(key)
        if split is None:
            out[key] = value
            continue
        names, suffix = split
        turb = [n for n in names if n in fields]
        rest = [n for n in names if n not in fields]
        if not turb:
            out[key] = value
            continue
        out[f'"({"|".join(rest)}){suffix}'] = value
        final = suffix.endswith('Final"')
        out[f'"({"|".join(turb)}){suffix}'] = turbulence_final if final else turbulence
    solvers.clear()
    solvers.update(out)
    return solvers


def _apply_solver_group_rules(writer, solvers):
    """Called by FvSolution.build() on the finished solvers dict."""
    try:
        if writer._region is not None and writer._region.isSolid():
            changes = _symmetric_energy_solvers(solvers)
            if changes:
                from foamflow.openfoam.generation_report import GenerationReport
                GenerationReport.current().warn(
                    f'fvSolution ({writer._rname}): the solid energy matrix is symmetric, so the '
                    'shared energy linear solver was written with its symmetric counterpart: '
                    + '; '.join(changes))
    except Exception as exc:
        writer_fault('fv_solution._apply_solver_group_rules', exc, dropped=True); logger.debug('solid energy symmetry pin skipped', exc_info=True)
    try:
        if writer._region is None or not writer._region.isSolid():
            _with_stationary_energy_solvers(solvers, _stationary_phases(writer))  # GG-349
    except Exception as exc:
        writer_fault('fv_solution._apply_solver_group_rules', exc, dropped=True); logger.debug('stationary-phase energy solver skipped', exc_info=True)
    try:
        _with_pbe_solver_group(solvers, r'"f.*"' in solvers or _kappa_default_seeded(writer))
    except Exception as exc:
        writer_fault('fv_solution._apply_solver_group_rules', exc, dropped=True); logger.debug('PBE f/kappa solver group skipped', exc_info=True)
    try:
        _with_poisson_wall_dist_solver(writer, solvers)  # GG-489
    except Exception as exc:
        writer_fault('fv_solution._apply_solver_group_rules', exc, dropped=True); logger.debug('Poisson wallDist yPsi solver skipped', exc_info=True)
    try:
        from foamflow.openfoam.solver import findSolver
        _with_alpha_diffusion_solver(writer, solvers, findSolver(getattr(writer, '_rname', None)))  # GG-698
    except Exception as exc:
        writer_fault('fv_solution._apply_solver_group_rules', exc, dropped=True); logger.debug('alpha diffusion linear solver skipped', exc_info=True)
    try:
        momentum = next((v for k, v in solvers.items()
                         if _split_momentum_key(k) and not k.endswith('Final"')), None)
        if momentum is None:
            return
        # Always read, so LinearSolverDefaultsProbe records the group default.
        turbulence = writer._read_solver_config('turbulence', deepcopy(momentum))
        if _turbulence_authored(writer._db):
            _with_turbulence_group(
                solvers, turbulence,
                _final_corrector(turbulence, writer._finalOverrides('turbulence')))
        # GG-334/428/431/455: user scalars (scalarTransport solves them under
        # their own name), species (`Yi`), `scalar` and compressible-VoF `T`
        # get their own entry when the scalar group is authored.
        scalar = writer._read_solver_config('scalar', deepcopy(momentum))
        if _turbulence_authored(writer._db, 'scalar'):
            _with_turbulence_group(
                solvers, scalar,
                _final_corrector(scalar, writer._finalOverrides('scalar')),
                fields=_scalar_fields(writer._db))
    except Exception:
        logger.debug('turbulence linear-solver group skipped', exc_info=True)


# --- GG-103 / GG-168 / GG-238: a Function1 alpha sub-cycle count. ----------
#
# v13 reads the count as a Function1 of the interface Courant number, under
# nAlphaSubCycles or else nSubCycles (twoPhaseSolver.C:47-51; multiphaseEuler
# phaseSystem.C:417-425); ten VoF tutorials write `nSubCycles polynomial
# (0 4);`. The page stores the text in multiphase/subCyclesFunction; when it
# is non-empty it replaces the integer.
_SUB_CYCLES_FUNCTION = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
                        + '/multiphase/subCyclesFunction')


def _with_function1_sub_cycles(alpha_block, db, rname=None):
    try:
        text = db.getValue(_mp(_SUB_CYCLES_FUNCTION, rname)) if db.exists(_mp(_SUB_CYCLES_FUNCTION, rname)) else ''
    except (LookupError, ValueError, TypeError, AttributeError):
        text = ''
    text = str(text or '').strip()
    if not text or not isinstance(alpha_block, dict):
        return alpha_block
    # ONE name (FF-0068): v13 takes nAlphaSubCycles before nSubCycles.
    alpha_block.pop('nAlphaSubCycles', None)
    alpha_block['nSubCycles'] = text
    return alpha_block


# --- GG-033: residualControl for the fvDOM intensity rays. -------------------
#
# fvDOM names its rays ILambda_<ray>_<band> (radiativeIntensityRay.C:35);
# hotRadiationRoomFvDOM carries `"ILambda.*" 1e-3;` in SIMPLE. The page stores
# the value in convergenceCriteria/radiationIntensity; blank writes nothing.
# A steady run takes a plain tolerance (singleRegionConvergenceControl.C:
# 52-75) and gets the block even when no other criterion is set; a
# transient one a tolerance/relTol dictionary
# (singleRegionCorrectorConvergenceControl.C:52-84), written only into a
# residualControl block the writer kept (an outer loop exists). fvDOM only.
_RADIATION_INTENSITY = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
                        + '/convergenceCriteria/radiationIntensity')


def _with_radiation_intensity_control(writer, data):
    db = writer._db
    try:
        value = db.getValue(_RADIATION_INTENSITY) if db.exists(_RADIATION_INTENSITY) else ''
        if not str(value or '').strip() or _is_zero(value):
            return
        if not (ModelsDB.isEnergyModelOn(db)
                and ModelsDB.getRadiationModel(db) == RadiationModel.FVDOM):
            return
    except (LookupError, ValueError, TypeError, AttributeError):
        return
    value = str(value).strip()
    algo = data.get('PIMPLE') if isinstance(data.get('PIMPLE'), dict) else data.get('SIMPLE')
    if not isinstance(algo, dict):
        return
    if GeneralDB.isTimeTransient():
        rc = algo.get('residualControl')
        if isinstance(rc, dict):
            rc['"ILambda.*"'] = value  # FA-A73-2: single values only (singleRegionConvergenceControl.C:52-60)
    else:
        rc = algo.get('residualControl')
        if not isinstance(rc, dict):
            rc = algo['residualControl'] = {}
        rc['"ILambda.*"'] = value


# --- GG-334 / GG-428 / GG-431 / GG-455: the scalar linear-solver group. ------
SCALAR_FIELDS = ('T', 'scalar', 'Yi')


def _scalar_fields(db):
    try:
        from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
        names = [name for _, name in written_scalars(db)]
    except Exception as exc:
        writer_fault('fv_solution._scalar_fields', exc); names = []
    return SCALAR_FIELDS + tuple(names)


# --- GG-698: the "alpha.*Diffusion" linear-solver entry. ---------------------
#
# incompressibleDriftFlux solves the alpha diffusion term on its own,
# `alpha1Eqn.solve(alpha1.name() + "Diffusion")` (incompressibleDriftFlux.C:200),
# a symmetric ddt-Laplacian matrix; dahl, mixerVessel2DMRF and tank3D state it
# as PCG/DIC 1e-6 relTol 0. Written only for that module, after "alpha.*" so
# the more specific pattern wins (patterns are tried last-first,
# dictionary.C:577-595).
ALPHA_DIFFUSION_KEY = '"alpha.*Diffusion"'
ALPHA_DIFFUSION_FINAL_KEY = '"alpha.*DiffusionFinal"'  # FA-RG3-2
ALPHA_DIFFUSION_DEFAULT = {'solver': 'PCG', 'preconditioner': 'DIC',
                           'tolerance': '1e-6', 'relTol': '0'}


def _with_alpha_diffusion_solver(writer, solvers, cmd):
    if not isinstance(solvers, dict):
        return solvers
    if getattr(cmd, 'solver_module', None) != 'incompressibleDriftFlux':
        return solvers
    solvers.pop(ALPHA_DIFFUSION_KEY, None)
    solvers[ALPHA_DIFFUSION_KEY] = writer._read_solver_config(
        'alphaDiffusion', dict(ALPHA_DIFFUSION_DEFAULT))
    # FA-RG3-2: on the final PIMPLE iteration (every iteration with one outer
    # corrector, pimpleLoopI.H:42) the solve asks for "<name>Final"
    # (fvMatrixSolve.C:313-325); written last so it wins over "alpha.*".
    final_overrides = getattr(writer, '_finalOverrides', None)
    solvers.pop(ALPHA_DIFFUSION_FINAL_KEY, None)
    solvers[ALPHA_DIFFUSION_FINAL_KEY] = _final_corrector(
        dict(solvers[ALPHA_DIFFUSION_KEY]),
        final_overrides('alphaDiffusion') if final_overrides else None)
    return solvers


# --- GG-489: the yPsi linear solver for the Poisson wall distance. ----------
#
# v13's Poisson patchDistMethod solves `fvm::laplacian(yPsi) == -1`
# (PoissonPatchDistMethod.C:85-94); with no `yPsi` entry the run stops on an
# undefined keyword. bubblePipe states PCG / preconditioner none / 1e-10 /
# relTol 0. Written when the Advanced Schemes wallDist `method` override is
# Poisson, in a fluid region.
YPSI_SOLVER = {'solver': 'PCG', 'preconditioner': 'none',
               'tolerance': '1e-10', 'relTol': '0'}


def _wall_dist_method(db):
    method = 'meshWave'
    for row in NumericalDB.iterSchemeOverrides(db) or []:
        if row.get('family') == 'wallDist' and row.get('key') == 'method':
            method = (str(row.get('scheme') or '').split() or [method])[0]
    return method


def _with_poisson_wall_dist_solver(writer, solvers):
    region = getattr(writer, '_region', None)
    if not isinstance(solvers, dict) or region is None or not region.isFluid():
        return solvers
    if _wall_dist_method(writer._db) == 'Poisson':
        solvers.setdefault('yPsi', dict(YPSI_SOLVER))
    return solvers


# --- GG-041 GG-044 GG-128 GG-413 GG-415 GG-418 GG-419: sweep counts, and
# GG-985 GG-129 GG-234 GG-407 GG-408 GG-414: the final GAMG preconditioner. ---
#
# Agent S's dialog stores each as an optional leaf; nothing stored writes
# nothing. Each goes to the dictionary v13 reads it from: nSweeps to a
# smoothSolver (smoothSolver.C:73, default 1); nPreSweeps / nPostSweeps to a
# GAMG solver (GAMGSolver.C:298, 305) or a GAMG preconditioner, which runs
# GAMGSolver::readControls (GAMGPreconditioner.C:76); nVcycles only to a GAMG
# preconditioner (GAMGPreconditioner.C:77 -- the GAMG solver never reads it);
# cacheAgglomeration to a GAMG preconditioner (GAMGSolver.C:297). The final
# block's preconditionerTolerance / nPreSweeps / nVcycles go to the Final
# entry's GAMG preconditioner (cavitatingBullet: 1e-6 there, 1e-7 outside).
_SWEEP_LEAVES = ('nSweeps', 'nPreSweeps', 'nPostSweeps', 'nVcycles',
                 'preconditionerCacheAgglomeration',
                 # SOL-012: GAMGSolver.C:313-315
                 'directSolveCoarsest', 'interpolateCorrection', 'scaleCorrection')


_GAMG_SWITCHES = ('directSolveCoarsest', 'interpolateCorrection', 'scaleCorrection')
_FINAL_GAMG_KEYS = ('preconditionerTolerance', 'nPreSweeps', 'nVcycles')


def _is_gamg_preconditioner(pre):
    return isinstance(pre, dict) and pre.get('preconditioner') == 'GAMG'


def _with_sweep_counts(config, db, xpath):
    if not isinstance(config, dict):
        return config
    stored = {}
    for leaf in _SWEEP_LEAVES:
        try:
            value = db.getValue(f'{xpath}/{leaf}')
        except (LookupError, ValueError, TypeError):
            continue
        if value not in (None, '') and str(value).strip():
            stored[leaf] = str(value).strip()
    if not stored:
        return config
    solver = config.get('solver')
    if solver == 'smoothSolver' and 'nSweeps' in stored:
        config['nSweeps'] = stored['nSweeps']
    if solver == 'GAMG':
        for key in ('nPreSweeps', 'nPostSweeps') + _GAMG_SWITCHES:
            if key in stored:
                config[key] = stored[key]
    pre = config.get('preconditioner')
    if solver != 'GAMG' and _is_gamg_preconditioner(pre):
        pre = dict(pre)
        for key in ('nPreSweeps', 'nPostSweeps', 'nVcycles') + _GAMG_SWITCHES:
            if key in stored:
                pre[key] = stored[key]
        if 'preconditionerCacheAgglomeration' in stored:
            pre['cacheAgglomeration'] = stored['preconditionerCacheAgglomeration']
        config['preconditioner'] = pre
    return config


def _with_final_gamg_extras(final, overrides):
    if not isinstance(final, dict) or not overrides:
        return final
    extras = {k: overrides[k] for k in _FINAL_GAMG_KEYS
              if overrides.get(k) not in (None, '')}
    if not extras:
        return final
    if final.get('solver') == 'GAMG':
        if 'nPreSweeps' in extras:
            final['nPreSweeps'] = extras['nPreSweeps']
        return final
    pre = final.get('preconditioner')
    if _is_gamg_preconditioner(pre):
        pre = dict(pre)
        if 'preconditionerTolerance' in extras:
            pre['tolerance'] = extras['preconditionerTolerance']
        for key in ('nPreSweeps', 'nVcycles'):
            if key in extras:
                pre[key] = extras[key]
        final['preconditioner'] = pre
    return final


def _update_final(final, overrides):
    final.update({k: v for k, v in overrides.items()
                  if v not in (None, '') and k not in _FINAL_GAMG_KEYS})
    return _with_final_gamg_extras(final, overrides)


# --- GG-054 GG-058: the solid displacement D from linearSolvers/D. ----------
#
# v13 solidDisplacement solves DEqn.solve() (solidDisplacement.C:189-205),
# reading the D entry. Unset, the GAMG / GaussSeidel 1e-06 / relTol 0.1 entry
# stays; stored, the group's controls replace it (beamEndLoad 1e-10 / 0.99,
# plateHole 1e-6 / 0.9). A GAMG choice keeps the coarsest-level clamp the
# writer computes from the mesh.
STRUCTURAL_D_KEY = '"(D|T|DFinal|TFinal)"'


def _with_authored_d_solver(writer):
    solvers = writer._data.get('solvers') if isinstance(writer._data, dict) else None
    if not isinstance(solvers, dict) or STRUCTURAL_D_KEY not in solvers:
        return writer
    if not _turbulence_authored(writer._db, 'D'):
        return writer
    base = dict(solvers[STRUCTURAL_D_KEY])
    config = writer._read_solver_config('D', dict(base))
    if not isinstance(config, dict):
        return writer
    if config.get('solver') == 'GAMG':
        config.setdefault('nCellsInCoarsestLevel', base.get('nCellsInCoarsestLevel', '10'))
    else:
        config.pop('nCellsInCoarsestLevel', None)
    solvers[STRUCTURAL_D_KEY] = config
    return writer


# --- GG-214 GG-313 GG-325: writer halves of agent S's 2261957e leaves. ------
#
# * checkMeshCourantNo (numericalConditions, boolean): v13 fluidSolver reads it
#   from the PIMPLE dict, default false (fluidSolver.C:69-80); only true is
#   written (engine2Valve2D states `no`, the default).
# * <region>/numerics/nNonOrthogonalCorrectors: the region's own count
#   (nonOrthogonalSolutionControl.C:48); empty keeps the case-wide value.
# * convergenceCriteria/G: residualControl G for the P1 model (hotRadiationRoom
#   `G 1e-3`); steady = plain value (singleRegionConvergenceControl.C:52-75),
#   transient = {tolerance; relTol 0} only into a kept block
#   (singleRegionCorrectorConvergenceControl.C:52-84), as for GG-033.
_CHECK_MESH_CO = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/checkMeshCourantNo'
_P1_G = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/convergenceCriteria/G'


def _optional_text(db, xpath):
    try:
        return str(db.getValue(xpath) or '').strip() if db.exists(xpath) else ''
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


def _with_s_final_push_controls(writer, data):
    db = writer._db
    algos = [data[k] for k in ('PIMPLE', 'SIMPLE') if isinstance(data.get(k), dict)]
    if not algos:
        return
    region = getattr(writer, '_region', None)
    fluid = region is None or getattr(region, 'isFluid', lambda: True)()
    if fluid and _optional_text(db, _CHECK_MESH_CO).lower() in ('true', '1', 'yes', 'on'):
        for algo in algos:  # AB1-C2: a steady case's SIMPLE block is read too (singleRegionSolutionControl.C:55-63)
            algo['checkMeshCourantNo'] = 'yes'
    try:
        from foamflow.openfoam.system.region_numerics import _value as _region_value
        n_orth = _region_value(getattr(writer, '_rname', '') or '', 'nNonOrthogonalCorrectors', db)
    except Exception as exc:
        writer_fault('fv_solution._with_s_final_push_controls', exc); n_orth = ''
    if n_orth.strip().isdigit() or (n_orth.strip()[:1] in ('+', '-') and n_orth.strip()[1:].isdigit()):  # any label
        for algo in algos:
            algo['nNonOrthogonalCorrectors'] = int(n_orth)
    g_value = _optional_text(db, _P1_G)
    if not g_value or _is_zero(g_value) or not fluid:
        return
    try:
        if not (ModelsDB.isEnergyModelOn(db) and ModelsDB.getRadiationModel(db) == RadiationModel.P1):
            return
    except (LookupError, ValueError, TypeError, AttributeError):
        return
    algo = algos[0]
    rc = algo.get('residualControl')
    if GeneralDB.isTimeTransient():
        if isinstance(rc, dict):
            rc['G'] = g_value  # FA-RL7-4: single values only (singleRegionConvergenceControl.C:52-60)
    else:
        if not isinstance(rc, dict):
            rc = algo['residualControl'] = {}
        rc['G'] = g_value


# --- GG-349: a stationary phase's energy is a symmetric matrix. -------------
#
# boilingBed (multiphaseEuler) carries a separate block for the packed solid:
#     "(e|h)\.solid.*" { PBiCGStab; DIC; ... }
# beside the shared "(e|h).*" PBiCGStab/DILU. The stationary phase has no
# convection, so its energy matrix is symmetric and v13 refuses DILU for it
# (lduMatrixPreconditioner.C:102 "Unknown symmetric matrix preconditioner
# DILU", reproduced on the tutorial with the solid block removed). The
# entries are the shared energy group, made symmetric, keyed on the phase
# name and written last (v13 tries regex keys in reverse order).
def _stationary_phases(writer) -> list:
    """OpenFOAM names of the region's stationary (solid / fixed-bed) phases."""
    from foamflow.openfoam.constant.fv_models_constant import FvModelsConstant
    return sorted(FvModelsConstant(writer._rname)._stationary_phase_names())


def _with_stationary_energy_solvers(solvers, phase_names):
    r"""Add `"(e|h)\.<phase>"` and `...Final` blocks for each stationary phase;
    returns the substitutions made."""
    changes = []
    if not isinstance(solvers, dict):
        return changes
    shared = solvers.get(r'"h(|\..*)"') or solvers.get(r'"e(|\..*)"')
    shared_final = (solvers.get(r'"h(|\..*)Final"') or solvers.get(r'"e(|\..*)Final"')
                    or shared)
    if not isinstance(shared, dict):
        return changes
    for name in phase_names or ():
        stem = r'"(e|h)\.' + name.replace('.', r'\.')
        for suffix, source in (('"', shared), ('Final"', shared_final)):
            block = deepcopy(source)
            _symmetric_entry(block, stem + suffix, changes)
            solvers[stem + suffix] = block
    return changes


# --- GG-241: the coupled vector solver (cavityCoupledU). --------------------
#
# fvMatrix::solve reads `type` (segregated by default, fvMatrixSolve.C:79-86);
# `coupled` solves the vector matrix with an LduMatrix solver (PBiCCCG,
# PBiCICG; preconditioners DILU, diagonal, none) that reads vector `tolerance`
# and `relTol`. The tutorial writes
#     "U.*" { type coupled; solver PBiCCCG; preconditioner DILU;
#             tolerance (1e-05 1e-05 1e-05); relTol (0 0 0); }
# A scalar field (k, epsilon, ...) cannot take a vector tolerance, so the
# momentum key is split: U gets the coupled block, the scalars that shared the
# key keep a segregated solver. Only the momentum group offers the choice.
COUPLED_SOLVERS = ('PBiCCCG', 'PBiCICG')
_COUPLED_PRECONDITIONERS = ('DILU', 'none', 'diagonal')


def _is_coupled_choice(group_name, solver) -> bool:
    return group_name == 'momentum' and solver in COUPLED_SOLVERS


def _vector_of(value) -> str:
    text = str(value).strip()
    return text if text.startswith('(') else f'({text} {text} {text})'


def _with_coupled_momentum(writer, solvers):
    if not isinstance(solvers, dict):
        return solvers
    try:
        stored = writer._db.getValue(
            f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/momentum/preconditioner")
    except (LookupError, ValueError, TypeError, AttributeError):
        stored = None
    precond = stored or 'DILU'   # LS-2: as stored, never converted (Save and Run refuse a pair v13 cannot run)
    out = {}
    for key, entry in solvers.items():
        split = _split_momentum_key(key)
        if (split is None or 'U' not in split[0] or not isinstance(entry, dict)
                or entry.get('solver') not in COUPLED_SOLVERS):
            out[key] = entry
            continue
        names, suffix = split
        coupled = {'type': 'coupled', 'solver': entry['solver'], 'preconditioner': precond}
        for leaf in ('tolerance', 'relTol'):
            if entry.get(leaf) not in (None, ''):
                coupled[leaf] = _vector_of(entry[leaf])
        for leaf in ('minIter', 'maxIter'):
            if entry.get(leaf) not in (None, ''):
                coupled[leaf] = entry[leaf]
        out[f'"U{suffix}'] = coupled
        rest = [n for n in names if n != 'U']
        if rest:
            scalar = {'solver': 'smoothSolver', 'smoother': 'GaussSeidel'}
            for leaf in ('tolerance', 'relTol'):
                if entry.get(leaf) not in (None, ''):
                    scalar[leaf] = entry[leaf]
            out[f'"({"|".join(rest)}){suffix}'] = scalar
    solvers.clear()
    solvers.update(out)
    return solvers


# FA-RG-12 / FA-RG3-1: groups whose matrix kind is fixed by the equation, or
# by the radiation model, get only the names OpenFOAM 13 registers for that
# kind. PCG / DIC / FDIC / DICGaussSeidel are symmetric-only, PBiCG / DILU /
# DILUGaussSeidel asymmetric-only (lduMatrixSolver.C:66-90, :102; PCG.C:34-35;
# DICPreconditioner.C:35-36). fvDOM's ray equation is asymmetric
# (radiativeIntensityRay.C:255-257), P1's G equation a Laplacian; age is
# convective (age.C:194-199); cellDisplacement, cellMotion, Phi, alpha
# diffusion and the solid D are Laplacians. A stored name of the other kind
# is written as its counterpart and reported.
_KIND_FIXED_GROUPS = frozenset({'age', 'cellDisplacement', 'cellMotion', 'Phi',
                                'alphaDiffusion', 'D'})


_TO_GROUP_KIND = {
    'symmetric': {'PBiCG': 'PBiCGStab', 'DILU': 'DIC', 'DILUGaussSeidel': 'DICGaussSeidel'},
    'asymmetric': {'PCG': 'PBiCGStab', 'DIC': 'DILU', 'FDIC': 'DILU',
                   'DICGaussSeidel': 'DILUGaussSeidel'},
}


def _radiation_matrix_kind():
    try:
        from foamflow.coredb.models_db import ModelsDB, RadiationModel
        if not ModelsDB.isRadiationModelOn():
            return None
        return {RadiationModel.P1: 'symmetric',
                RadiationModel.FVDOM: 'asymmetric'}.get(ModelsDB.getRadiationModel())
    except Exception:
        return None


def _group_matrix_kind(group_name):
    if group_name == 'radiation':
        return _radiation_matrix_kind()
    if group_name in _KIND_FIXED_GROUPS:
        return _GROUP_MATRIX_KIND.get(group_name)
    return None


def _to_group_kind(config, kind):
    table = _TO_GROUP_KIND.get(kind)
    if not table or not isinstance(config, dict):
        return config
    out = dict(config)
    for key in ('solver', 'preconditioner', 'smoother'):
        if isinstance(out.get(key), str) and out[key] in table:
            out[key] = table[out[key]]
    precond = out.get('preconditioner')
    if isinstance(precond, dict):
        precond = dict(precond)
        for key in ('preconditioner', 'smoother'):
            if isinstance(precond.get(key), str) and precond[key] in table:
                precond[key] = table[precond[key]]
        out['preconditioner'] = precond
    return out


_read_solver_config_before_group_kind = FvSolution._read_solver_config


def _read_solver_config_group_kind(self, group_name, default_config,
                                   fallback_group=None):
    config = _read_solver_config_before_group_kind(self, group_name, default_config,
                                                   fallback_group)
    safe = _to_group_kind(config, _group_matrix_kind(group_name))
    if safe != config:
        _report_legacy(self, f'{group_name} linear solver', 'name',
                       f'the {_group_matrix_kind(group_name)}-matrix counterpart')
    return safe


FvSolution._read_solver_config = _read_solver_config_group_kind

_finalOverrides_before_group_kind = FvSolution._finalOverrides


def _finalOverrides_group_kind(self, group_name, fallback_group=None):
    return _to_group_kind(_finalOverrides_before_group_kind(self, group_name, fallback_group),
                          _group_matrix_kind(group_name))


FvSolution._finalOverrides = _finalOverrides_group_kind

_linear_solver_matrix_kinds_before_group_kind = linear_solver_matrix_kinds


def linear_solver_matrix_kinds():  # noqa: F811
    """`linear_solver_matrix_kinds`, plus the radiation group by its model."""
    kinds = _linear_solver_matrix_kinds_before_group_kind()
    kind = _radiation_matrix_kind()
    if kind:
        kinds['radiation'] = kind
    return kinds


class _GroupConfigReader:
    """The part of FvSolution `_read_solver_config` needs: the database."""

    def __init__(self, db):
        self._db = db

    def _isTransonic(self):
        return False


def read_phi_solver_config(db, _xpath, default_config):
    """The potentialFoam `Phi` entry from the Phi linear-solver group, read
    the way every other group is (FA-RG3-3; OpenFOAM 13
    lduMatrixPreconditioner.C:82, lduMatrixSmoother.C:48)."""
    return FvSolution._read_solver_config(_GroupConfigReader(db), 'Phi', dict(default_config))


# FA-RG3-5: the shock group feeds one shockFluid entry holding U (diagonal
# when inviscid, ddt + laplacian when viscous: symmetric) and k / epsilon /
# omega / nuTilda (convective: asymmetric), so only names OpenFOAM 13
# registers for both kinds can be written (shockFluid/momentumPredictor.C:45-60;
# lduMatrixSolver.C:52-90). `diagonal` is refused for any non-diagonal matrix.
_SINGLE_KIND_NAMES = frozenset({'PCG', 'PBiCG', 'DIC', 'FDIC', 'DILU',
                                'DICGaussSeidel', 'DILUGaussSeidel'})


_MIXED_KIND_GROUPS = frozenset({'shock'})


def _to_mixed_kind(config, final=False):
    if not isinstance(config, dict):
        return config
    out = dict(config)
    if out.get('solver') in ('PCG', 'PBiCG'):
        out['solver'] = 'PBiCGStab'
    if out.get('solver') == 'diagonal':
        if final:
            out.pop('solver')
        else:
            out['solver'] = 'smoothSolver'
            out.pop('preconditioner', None)
            out['smoother'] = 'GaussSeidel'
    if out.get('smoother') in _SINGLE_KIND_NAMES:
        out['smoother'] = 'GaussSeidel'
    precond = out.get('preconditioner')
    if isinstance(precond, str) and precond in _SINGLE_KIND_NAMES:
        out['preconditioner'] = ('GAMG' if final
                                 else {'preconditioner': 'GAMG', 'smoother': 'GaussSeidel'})
    elif isinstance(precond, dict) and precond.get('smoother') in _SINGLE_KIND_NAMES:
        out['preconditioner'] = dict(precond, smoother='GaussSeidel')
    return out


_group_matrix_kind_before_mixed = _group_matrix_kind


def _group_matrix_kind(group_name):  # noqa: F811
    if group_name in _MIXED_KIND_GROUPS:
        return 'mixed'
    return _group_matrix_kind_before_mixed(group_name)


_to_group_kind_before_mixed = _to_group_kind


def _to_group_kind(config, kind, final=False):  # noqa: F811
    if kind == 'mixed':
        return _to_mixed_kind(config, final)
    return _to_group_kind_before_mixed(config, kind)


def _finalOverrides_group_kind(self, group_name, fallback_group=None):  # noqa: F811
    return _to_group_kind(_finalOverrides_before_group_kind(self, group_name, fallback_group),
                          _group_matrix_kind(group_name), final=True)


FvSolution._finalOverrides = _finalOverrides_group_kind
# FA-RG3-4: fvMatrix::solve reads <field>Final on the final PIMPLE iteration
# (src/finiteVolume/fvMatrices/fvMatrix/fvMatrixSolve.C:282-345). The alpha,
# cellDisplacement and D keys ("alpha.*", "cellDisplacement.*",
# "(D|T|DFinal|TFinal)") also match the Final names, so an authored Final
# Corrector Override gets its own entry: a later regex wins over an earlier one
# and an exact key over every regex. Nothing changes without an override.
_GROUP_FINAL_KEYS = (
    ('alpha', '"alpha.*"', '"alpha.*Final"'),
    ('cellDisplacement', '"cellDisplacement.*"', 'cellDisplacementFinal'),
    ('D', STRUCTURAL_D_KEY, 'DFinal'),
)


def _with_group_final_overrides(writer):
    data = getattr(writer, '_data', None)
    solvers = data.get('solvers') if isinstance(data, dict) else None
    if not isinstance(solvers, dict):
        return writer
    for group, base_key, final_key in _GROUP_FINAL_KEYS:
        base = solvers.get(base_key)
        if not isinstance(base, dict) or final_key in solvers:
            continue
        overrides = writer._finalOverrides(group)
        if overrides:
            solvers[final_key] = _final_corrector(base, overrides)
    return writer


_build_before_group_finals = FvSolution.build


def _build_group_finals(self):
    result = _build_before_group_finals(self)
    try:
        _with_group_final_overrides(self)
    except Exception:
        logger.debug('group Final overrides skipped', exc_info=True)
    return result


FvSolution.build = _build_group_finals


# GAP-V02-10/11/16: absoluteEnthalpy / absoluteInternalEnergy solve the field ha / ea
# (absoluteEnthalpy.H:73-76, absoluteInternalEnergy.H:74-77): the energy solver, relaxation
# and residual-control entries are written under that name too.
_build_before_absolute_energy = FvSolution.build


def _build_absolute_energy_names(self):
    result = _build_before_absolute_energy(self)
    try:
        from foamflow.openfoam.v13 import absolute_energy as _ae
        _ae.rename_solution_keys(self._data, _ae.energy_of(getattr(self, '_rname', '')))
    except Exception:
        logger.debug('absolute energy names skipped', exc_info=True)
    return result


FvSolution.build = _build_absolute_energy_names


# --- D12-NUM GAP-V01-69: the coupled LduMatrix SmoothSolver. ----------------
#
# SmoothSolver is registered in both LduMatrix solver tables (lduSolvers.C:47-49,
# TypeName "SmoothSolver", SmoothSolver.H:72). It reads nSweeps (default 1,
# SmoothSolver.C:45, 55-59) and the `smoother` (LduMatrixSmoother.C:39, no
# default), whose LduMatrix table holds GaussSeidel only (lduSmoothers.C:29-33);
# it reads no preconditioner. tolerance / relTol are the field type
# (LduMatrixSolver.C:146-151), so U takes vectors as for PBiCCCG. The coupled
# block is the GG-241 one with the preconditioner replaced by smoother/nSweeps.
COUPLED_SMOOTH_SOLVER = 'SmoothSolver'
COUPLED_SOLVERS = COUPLED_SOLVERS + (COUPLED_SMOOTH_SOLVER,)
_COUPLED_SMOOTHER = 'GaussSeidel'
_with_coupled_momentum_preconditioned = _with_coupled_momentum


def _with_coupled_momentum(writer, solvers):  # noqa: F811
    _with_coupled_momentum_preconditioned(writer, solvers)
    if not isinstance(solvers, dict):
        return solvers
    n_sweeps = _optional_text(
        writer._db, f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/momentum/nSweeps")
    for key, entry in solvers.items():
        if (isinstance(entry, dict) and entry.get('type') == 'coupled'
                and entry.get('solver') == COUPLED_SMOOTH_SOLVER):
            block = {k: v for k, v in entry.items() if k != 'preconditioner'}
            block['smoother'] = _COUPLED_SMOOTHER
            if n_sweeps:
                block['nSweeps'] = n_sweeps
            solvers[key] = block
    return solvers


def _kinematicPRef(db, rname, value):
    """RV-WR-3 (FA-A21-3): pRefValue is a value of p (incompressibleFluid.C:76
    pressureReference(p_, ...); findRefCell.C:46 `<p>RefValue`). On a
    kinematic-pressure module p is p/rho, so the Pa reference is divided by the
    density 0/p is divided by (boundary_conditions.p._kinematicDensity)."""
    from foamflow.openfoam.function_objects.case_density import isKinematicPressureModule
    if not isKinematicPressureModule():
        return value
    from types import SimpleNamespace
    from foamflow.openfoam.boundary_conditions.p import _kinematicDensity
    rho = _kinematicDensity(SimpleNamespace(_field='p', _db=db, _region=SimpleNamespace(rname=rname or '')))
    return '%.12g' % (float(value) / rho) if rho else value


# FA-A24-3. The MULES iteration count and "is the alpha linear solver
# authored" probe the rotating-MRF branch uses to keep authored settings.
_NMULES = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
           + '/multiphase/numberOfMulesIterations')


def _solver_group_authored(db, group_name) -> bool:
    try:
        return bool(db.getValue(f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}"
                                f"/linearSolvers/{group_name}/solver"))
    except (LookupError, ValueError, TypeError):
        return False


# FA-A24-4. The Numerical Conditions counts the moving-mesh shockFluid PIMPLE
# block reads (pimpleLoop.C:40, pisoControl.C:47,
# nonOrthogonalSolutionControl.C:48).
_NOUTER = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/maxIterationsPerTimeStep'
_NCORR_PIMPLE = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfCorrectors'
_NNONORTH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfNonOrthogonalCorrectors'


# Step E (GAP-V01-81): the cache sub-dictionary v13 solution.C:47-50 reads (cache_.found(name) at
# :216-225, `active` default true), from the `cache` rows of the Advanced Scheme Overrides table.
# motorBikeSteady / oscillatingInlet: `cache { grad(U); }`, a bare word.
def _cache_entries(db):
    from PyFoam.Basics.DataStructures import Unparsed
    cache = {}
    for override in NumericalDB.iterSchemeOverrides(db):
        if override['family'] != 'cache' or not override['key']:
            continue
        cache[__import__('foamflow.openfoam.system.fv_schemes', fromlist=['x']).schemeKeyword(override['key'])] = override['scheme'] or Unparsed('')  # PF-16
    return cache


_build_before_cache = FvSolution.build


def _build_with_cache(self):
    result = _build_before_cache(self)
    cache = _cache_entries(self._db)
    if cache and isinstance(self._data, dict):
        self._data['cache'] = cache
    return result


FvSolution.build = _build_with_cache


# GAP-V01-80: GAMG processor agglomeration. GAMGAgglomeration.C:252-256 reads
# processorAgglomerator from the GAMG solver (or GAMG preconditioner) dictionary;
# only procFaces reads nAgglomeratingCells, and requires it
# (procFacesGAMGProcAgglomeration.C:226). LBend p_rgh: fvSolution:33-40.
_SWEEP_LEAVES = _SWEEP_LEAVES + ('processorAgglomerator', 'nAgglomeratingCells')
_GAMG_SWITCHES = _GAMG_SWITCHES + ('processorAgglomerator', 'nAgglomeratingCells')

_with_sweep_counts_before_proc_agglom = _with_sweep_counts


def _with_sweep_counts(config, db, xpath):
    config = _with_sweep_counts_before_proc_agglom(config, db, xpath)
    if isinstance(config, dict):
        for entry in (config, config.get('preconditioner')):
            if isinstance(entry, dict) and entry.get('processorAgglomerator') != 'procFaces':
                entry.pop('nAgglomeratingCells', None)
    return config


# GAP-V01-78: processorAgglomerator manual reads processorAgglomeration, a
# List<Tuple2<label, List<labelList>>> (manualGAMGProcAgglomeration.C:57, .H:96):
# ( (mergeLevel ((p p) (p p))) ... ), each cluster combined onto its first
# processor (.H:30-48). Stored as "level:(p p) (p p);level:(p p)".
_SWEEP_LEAVES = _SWEEP_LEAVES + ('processorAgglomeration',)
_GAMG_SWITCHES = _GAMG_SWITCHES + ('processorAgglomeration',)


def processor_agglomeration_rows(text):
    """[(level, groups)] from the stored "level:(p p) (p p);..." text."""
    rows = []
    for part in str(text or '').split(';'):
        if part.strip():
            level, _, groups = part.partition(':')
            rows.append((level.strip(), groups.strip()))
    return rows


def parse_processor_agglomeration(rows):
    """[[level, [[p, ...], ...]], ...] from [(level, groups)]; ValueError when a
    level or processor is not a non-negative integer, a level repeats, or a
    processor appears twice within one level."""
    import re
    result, levels = [], set()
    for level_text, groups_text in rows:
        level_text, groups_text = str(level_text).strip(), str(groups_text).strip()
        if not re.fullmatch(r'\d+', level_text):
            raise ValueError(f'Merge level "{level_text}" must be a non-negative integer.')
        level = int(level_text)
        if level in levels:
            raise ValueError(f'Merge level {level} is given more than once.')
        levels.add(level)
        if not re.fullmatch(r'(\s*\([^()]*\)\s*)+', groups_text):
            raise ValueError(f'Level {level}: write the processor groups as (0 1) (2 3).')
        groups, seen = [], set()
        for group_text in re.findall(r'\(([^()]*)\)', groups_text):
            items = group_text.split()
            if not items or not all(re.fullmatch(r'\d+', i) for i in items):
                raise ValueError(f'Level {level}: group "({group_text.strip()})" must hold '
                                 'non-negative integer processor numbers.')
            group = [int(i) for i in items]
            for proc in group:
                if proc in seen:
                    raise ValueError(f'Level {level}: processor {proc} is in more than one group.')
                seen.add(proc)
            groups.append(group)
        result.append([level, groups])
    return result


_with_sweep_counts_before_manual_agglom = _with_sweep_counts


def _with_sweep_counts(config, db, xpath):
    config = _with_sweep_counts_before_manual_agglom(config, db, xpath)
    if isinstance(config, dict):
        for entry in (config, config.get('preconditioner')):
            if not isinstance(entry, dict):
                continue
            text = entry.pop('processorAgglomeration', '')
            if entry.get('processorAgglomerator') == 'manual':
                try:
                    table = parse_processor_agglomeration(processor_agglomeration_rows(text))
                except ValueError as error:
                    logger.warning('processorAgglomeration not written: %s', error)
                    table = []
                if table:
                    entry['processorAgglomeration'] = table
                else:
                    entry.pop('processorAgglomerator', None)
    return config


# RV-GEN-1 (GAP-V01-80): procFaces requires nAgglomeratingCells
# (procFacesGAMGProcAgglomeration.C:226, lookup<label>, no default). Generation
# refuses the stored case first (setup_api.rules.generation_refusals); this
# guard keeps any other path from writing procFaces without its cell count.
_with_sweep_counts_before_procfaces_guard = _with_sweep_counts


def _with_sweep_counts(config, db, xpath):
    config = _with_sweep_counts_before_procfaces_guard(config, db, xpath)
    if isinstance(config, dict):
        for entry in (config, config.get('preconditioner')):
            if (isinstance(entry, dict) and entry.get('processorAgglomerator') == 'procFaces'
                    and not str(entry.get('nAgglomeratingCells', '')).strip()):
                logger.warning('%s: processorAgglomerator procFaces not written: '
                               'nAgglomeratingCells is empty', xpath)
                entry.pop('processorAgglomerator', None)
                entry.pop('nAgglomeratingCells', None)
    return config


# RV-GEN-2 (GAP-V01-78): manualGAMGProcAgglomeration.C:119 sizes procAgglomMap(nProcs, -1)
# and :133 indexes it with every processor of a cluster, so each id must lie in
# 0..nProcs-1. The agglomerator is built only when nProcs > 1 (GAMGAgglomeration.C:251).
def subdomain_count():
    """The case's numberOfSubdomains when it runs in parallel (> 1), else None."""
    try:
        from foamflow.openfoam import parallel
        n = int(parallel.getNP())
    except Exception:  # noqa: BLE001 -- no project open: the count is not known
        return None
    return n if n > 1 else None


def processor_agglomeration_range_error(table, n_procs) -> str:
    """'' when every processor of the parsed table lies in 0..n_procs-1."""
    if not n_procs:
        return ''
    for level, groups in table:
        for group in groups:
            for proc in group:
                if proc >= n_procs:
                    return (f'Level {level}: processor {proc} is outside 0..{n_procs - 1} '
                            f'(the case runs on {n_procs} subdomains).')
    return ''


# NUM-D4b (user decision 15 Nov 2026, "Yes, add marker"): a value the user set
# always wins, even when it equals the shipped default; the strict
# multiphaseEuler phase-fraction set (NUM-D4) fills only values never set.
# The set replaces four stored values; each has an optional marker leaf
# multiphase/<leaf>UserSet: true = the user's value, written as is; false =
# automatic; absent (old projects) = the NUM-D4 rule (a value that differs from
# the shipped default counts as set). MULESCorrRelax, the alpha tolerance and
# PIMPLE correctPhi are filled only when absent or unauthored, so they need no
# marker. OpenFOAM 13: phaseSystem.C:415-440 (nAlphaSubCycles, nCorrectors,
# MULES), MULES.C:43-73 (nIter default 3, globalBounds default false).
# Wired here, at the module tail, so no cited line above moves.
USER_SET_SUFFIX = 'UserSet'
STRICT_ALPHA_DEFAULTS = {          # what the strict set writes for an unset value
    'numberOfCorrectors': '3',
    'maxIterationsPerTimeStep': '3',
    'numberOfMulesIterations': '1',
    'mulesGlobalBounds': 'true',
}
_MULTIPHASE = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase'
_GLOBAL_BOUNDS = _MULTIPHASE + '/mulesGlobalBounds'
_MARKED_COUNTS = {_NCORR: 'numberOfCorrectors', _NSUB: 'maxIterationsPerTimeStep',
                  _NMULES: 'numberOfMulesIterations'}


def alpha_value_user_set(db, leaf, rname=None):
    """True (the user's value), False (automatic) or None (no marker: old rule)."""
    xpath = _mp(f'{_MULTIPHASE}/{leaf}{USER_SET_SUFFIX}', rname)
    try:
        if not db.exists(xpath):
            return None
        text = str(db.getValue(xpath) or '').strip().lower()
    except (LookupError, ValueError, TypeError, AttributeError):
        return None
    return {'true': True, 'false': False}.get(text)


def strict_alpha_applies(rname=None):
    """True when the NUM-D4 strict set governs the alpha block of a case:
    multiphaseEuler without a stationary phase in any region."""
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        if not (is_multiphase_euler(rname=rname) if rname is not None else _caseEuler()):
            return False
        if rname is not None:
            return not stationary_phase_drops_mules(rname)
        from foamflow.coredb.coredb import CoreDB
        regions = CoreDB().getRegions() or ['']
        return not any(stationary_phase_drops_mules(r) for r in regions)
    except Exception as exc:
        writer_fault('fv_solution.strict_alpha_applies', exc)
        return False


_mp_count_before_user_set = _mp_count


def _mp_count(db, xpath, schema_default, fallback, rname=None):
    leaf = _MARKED_COUNTS.get(xpath)
    marked = alpha_value_user_set(db, leaf, rname) if leaf else None
    if marked is False:
        return fallback
    if marked is True:
        try:
            value = db.getValue(_mp(xpath, rname))
        except (LookupError, ValueError, TypeError):
            value = None
        if value is not None and str(value).strip():
            return int(value)
        return fallback
    return _mp_count_before_user_set(db, _mp(xpath, rname), schema_default, fallback)


_with_function1_sub_cycles_before_user_set = _with_function1_sub_cycles


def _with_function1_sub_cycles(alpha_block, db, rname=None):
    # Only the strict set adds `globalBounds yes` without a stored switch-on
    # (_getMULESSettings writes it from mulesGlobalBounds == true); a user who
    # left it off on purpose keeps v13's default (off).
    mules = alpha_block.get('MULES') if isinstance(alpha_block, dict) else None
    if (isinstance(mules, dict) and mules.get('globalBounds') == 'yes'
            and alpha_value_user_set(db, 'mulesGlobalBounds', rname) is True):
        try:
            stored = str(db.getValue(_mp(_GLOBAL_BOUNDS, rname)) or '').strip().lower() \
                if db.exists(_mp(_GLOBAL_BOUNDS, rname)) else ''
        except (LookupError, ValueError, TypeError, AttributeError):
            stored = ''
        if stored != 'true':
            mules.pop('globalBounds')
    return _with_function1_sub_cycles_before_user_set(alpha_block, db, rname)


# DFX-A9 (user-approved, the NUM-D4b pattern): the stationary-phase branch drops
# MULESCorr automatically, but a MULES variant the user picked on purpose is
# written as is. Marker multiphase/useSemiImplicitMulesUserSet: true = the stored
# useSemiImplicitMules is written in every case (yes adds MULESCorrRelax as the
# strict set has it); false / absent = the automatic rule, so old projects are
# unchanged. OpenFOAM 13 phaseSystem.C:433-435 reads MULESCorr (default false)
# and MULESCorrRelax (default 0.5) for every phase system, a stationary one too.
# Wired here, at the module tail, so no cited line above moves.
_SEMI_IMPLICIT_MULES = _MULTIPHASE + '/useSemiImplicitMules'
_with_function1_sub_cycles_before_mules_user_set = _with_function1_sub_cycles


def _with_function1_sub_cycles(alpha_block, db, rname=None):
    if isinstance(alpha_block, dict) and alpha_value_user_set(db, 'useSemiImplicitMules', rname) is True:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        if is_multiphase_euler(rname=rname):
            semi = str(db.getValue(_mp(_SEMI_IMPLICIT_MULES, rname)) or '').strip().lower() == 'true'
            alpha_block['MULESCorr'] = 'yes' if semi else 'no'
            if semi:
                alpha_block.setdefault('MULESCorrRelax', 0.5)
    return _with_function1_sub_cycles_before_mules_user_set(alpha_block, db, rname)


# FF-0378 (D-WIRE): the Scalar convergence criterion was written under the literal
# key `scalar`. v13 matches a residualControl key against the name of the field whose
# residual was recorded (convergenceControlTemplates.C:31-50, residualControlIndex;
# Residuals.C:132 keys the table by SolverPerformance::fieldName, the solved field's
# name), so a user scalar named anything but `scalar` was never checked. The entry is
# written once per user-defined scalar of this region, under the name the case writes
# (scalar_transport.written_name); a phase scalar carries its phase.
def _user_scalar_control_names(db, rname) -> list:
    from foamflow.openfoam.system.scalar_transport import written_name
    names = []
    try:
        rows = list(db.getUserDefinedScalars())
    except Exception as exc:
        writer_fault('fv_solution._user_scalar_control_names', exc)
        return names
    for sid, name in rows:
        if not name:
            continue
        try:
            region = db.getValue(f'models/userDefinedScalars/scalar[@scalarID="{sid}"]/region') or ''
        except Exception:
            region = ''
        if rname and region and region != rname:
            continue
        written = written_name(db, sid, name)
        if written not in names:
            names.append(written)
    return names


_build_before_scalar_control_names = FvSolution.build


def _build_scalar_control_names(self):
    result = _build_before_scalar_control_names(self)
    data = self._data
    if not isinstance(data, dict):
        return result
    try:
        names = None
        for algo_key in ('PIMPLE', 'SIMPLE'):
            algo = data.get(algo_key)
            rc = algo.get('residualControl') if isinstance(algo, dict) else None
            if not isinstance(rc, dict) or 'scalar' not in rc:
                continue
            if names is None:
                names = _user_scalar_control_names(self._db, getattr(self, '_rname', None))
            if not names or names == ['scalar']:
                continue
            value = rc.pop('scalar')
            for name in names:
                rc.setdefault(name, dict(value) if isinstance(value, dict) else value)
    except Exception as exc:
        writer_fault('fv_solution._build_scalar_control_names', exc)
    return result


_build_scalar_control_names.__wrapped__ = _build_before_scalar_control_names
FvSolution.build = _build_scalar_control_names


# LS-3 (owner answer 2026-11-19): a stored symmetric-only preconditioner or
# smoother (DIC, FDIC, DICGaussSeidel) on the momentum, turbulence or scalar
# group is written as stored, never rewritten to DILU / DILUGaussSeidel. Such a
# stored name is flagged when the project opens and refused at Save, Save As
# and Run until it is changed by hand (linear_solver_rules.smoother_refusals and
# pair_refusal; services/setup_api/rules numerics.linearSolverPair). A default
# (nothing stored) never names one on these groups. The three call sites of
# _read_solver_config look the name up when they run.
_asymmetric_safe_converting = _asymmetric_safe


def _asymmetric_safe(group_name, field, value):  # noqa: F811
    """The stored name, as stored (LS-3)."""
    return value


_asymmetric_safe.__wrapped__ = _asymmetric_safe_converting


# LS-6 (2026-11-19): a GAMG preconditioner builds its agglomeration from its own
# dictionary (GAMGPreconditioner.C:42-56 hands it to GAMGSolver as controlDict,
# GAMGSolver.C:78 GAMGAgglomeration::New(matrix_, controlDict_)), so it reads
# nCellsInCoarsestLevel (GAMGAgglomeration.C:243-245, default 10), agglomerator
# (GAMGAgglomeration.C:302, default faceAreaPair), mergeLevels
# (pairGAMGAgglomeration.C:46, default 1) and, for dummy, nLevels
# (dummyAgglomeration.C:53, required) there. Under a Krylov solver with a GAMG
# preconditioner the stored values are written in the preconditioner
# dictionary, where v13 reads them, not in the solver's, where it does not.
_PRECOND_AGGLOMERATION_KEYS = ('nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels', 'nLevels')
_with_sweep_counts_before_precond_agglomeration = _with_sweep_counts


def _with_sweep_counts(config, db, xpath):  # noqa: F811
    config = _with_sweep_counts_before_precond_agglomeration(config, db, xpath)
    if not isinstance(config, dict) or config.get('solver') == 'GAMG':
        return config
    pre = config.get('preconditioner')
    if not _is_gamg_preconditioner(pre):
        return config
    pre = dict(pre)
    for key in _PRECOND_AGGLOMERATION_KEYS:
        if key in config:
            pre[key] = config.pop(key)
    config['preconditioner'] = _with_agglomeration_levels(pre)
    return config


_with_sweep_counts.__wrapped__ = _with_sweep_counts_before_precond_agglomeration


# T8-S6 (A6-2): the modules whose pressure matrix is symmetric when not transonic, derived from
# OpenFOAM 13 rather than listed by experience. Every v13 module that solves a pressure
# equation assembles it from fvm::laplacian plus, for a compressible phase, psi*fvm::ddt (both
# symmetric); the only asymmetric term is fvm::div(phid, p|p_rgh), and every module adds it
# under pimple.transonic() alone: isothermalFluid/correctPressure.C:100-131 and
# correctBuoyantPressure.C:144 (fluid, multicomponentFluid and XiFluid derive from it),
# compressibleVoF/pressureCorrector.C:95-124 (compressibleMultiphaseVoF/pressureCorrector.C has
# no fvm::div term at all), multiphaseEuler/compressibilityEqns.C:72-88.
# The incompressible modules (incompressibleFluid, incompressibleVoF,
# incompressibleMultiphaseVoF, incompressibleDriftFlux, incompressibleDenseParticleFluid)
# have no compressibility term at all. The p group is the pressure solve of each (p, or p_rgh
# through the p_rgh entry's fallback_group 'p'). shockFluid (density-based, explicit) solves no
# pressure equation and returns before this list is read; solid and solidDisplacement have no p.
# incompressibleVoF was missing, so PBiCGStab + DILU on p was accepted there and v13 stopped
# with "Unknown symmetric matrix preconditioner DILU" (area 6 s0-0004, s1-0010).
V13_PRESSURE_MODULES = frozenset({
    'incompressibleFluid', 'isothermalFluid', 'fluid', 'multicomponentFluid', 'XiFluid',
    'incompressibleVoF', 'compressibleVoF', 'incompressibleMultiphaseVoF', 'compressibleMultiphaseVoF',
    'incompressibleDriftFlux', 'multiphaseEuler', 'incompressibleDenseParticleFluid'})
_SYMMETRIC_P_MODULES = V13_PRESSURE_MODULES  # noqa: F811 -- T8-S6 end-of-file override


# HS-1: the modules whose pressure equation HAS a transonic formulation, derived from OpenFOAM 13
# (tag 20260212). Of V13_PRESSURE_MODULES, only these add the one asymmetric pressure term,
# fvm::div(phid, p|p_rgh), and only under pimple.transonic():
#   isothermalFluid/correctPressure.C:100 and correctBuoyantPressure.C:112 (fluid, multicomponentFluid
#   and XiFluid derive from isothermalFluid), compressibleVoF/pressureCorrector.C:96-124,
#   multiphaseEuler/compressibilityEqns.C:74-88.
# compressibleMultiphaseVoF/pressureCorrector.C:84-106 has no transonic branch: its p_rgh matrix is
# psi*correction(fvm::ddt(p_rgh)) - fvm::laplacian(rAUf, p_rgh), symmetric whatever the switch says
# (`transonic` is read by fluidSolutionControl.C:52 and never used there). The incompressible modules
# have no compressibility term at all.
V13_TRANSONIC_PRESSURE_MODULES = frozenset({
    'fluid', 'isothermalFluid', 'multicomponentFluid', 'XiFluid', 'compressibleVoF', 'multiphaseEuler'})


def pressure_matrix_is_transonic(module, transonic: bool) -> bool:
    """The one rule for the pressure matrix kind and the `transonic` switch: a transonic case
    (FvSolution._isTransonic) runs the asymmetric transonic pressure equation only in a module
    of V13_TRANSONIC_PRESSURE_MODULES. A module outside V13_PRESSURE_MODULES (film modules,
    shockFluid, an unresolved module) keeps the case's transonic flag as before; this rule does
    not judge it."""
    if not transonic:
        return False
    if module in V13_PRESSURE_MODULES:
        return module in V13_TRANSONIC_PRESSURE_MODULES
    return True


def _transonicPressure(self) -> bool:
    """True when this case's pressure equation is the transonic (asymmetric) one: the regime
    is transonic AND the module has a transonic formulation. linear_solver_matrix_kinds(),
    _constructSolversP(), the p_rgh default and the SIMPLE/PIMPLE `transonic` key all ask this."""
    if not self._isTransonic():
        return False
    from foamflow.openfoam.v13_support import active_module    # the case's module (None: not judged)
    return pressure_matrix_is_transonic(active_module(), True)


FvSolution._transonicPressure = _transonicPressure
_GroupConfigReader._transonicPressure = lambda self: False


# FF-H1369 (R2T-A, 2026-11-27): the high-speed package relaxes the pressure EQUATION at 1 so that
# fvMatrix::relax() tops the transonic pressure matrix up to diagonal dominance (see the
# highSpeedFluid block of build). It named only p / pFinal. A buoyant case (0/p_rgh written,
# pressure_formulation.solves_p_rgh) solves p_rgh instead: OpenFOAM 13 calls p_rghEqn.relax() in
# the transonic branch of isothermalFluid/correctBuoyantPressure.C:155, and fvMatrix::
# relaxationFactor() (fvMatrix.C:578-599) returns 0 for a field with no equation entry, so
# relax(0) returns at once (fvMatrix.C:605-608) and the buoyant transonic matrix was never
# conditioned. The p entries are mirrored onto p_rgh / p_rghFinal (an entry already present wins).
_build_before_prgh_transonic_relax = FvSolution.build


def _build_prgh_transonic_relax(self):
    result = _build_before_prgh_transonic_relax(self)
    try:
        data = self._data
        rf = data.get('relaxationFactors') if isinstance(data, dict) else None
        eqs = rf.get('equations') if isinstance(rf, dict) else None
        if (isinstance(eqs, dict) and 'p' in eqs and self._region.isFluid()
                and self._transonicPressure()):
            from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh
            if solves_p_rgh(db=self._db):
                for src, dst in (('p', 'p_rgh'), ('pFinal', 'p_rghFinal')):
                    if src in eqs:
                        eqs.setdefault(dst, eqs[src])
    except Exception as exc:
        writer_fault('fv_solution._build_prgh_transonic_relax', exc)
    return result


_build_prgh_transonic_relax.__wrapped__ = _build_before_prgh_transonic_relax
FvSolution.build = _build_prgh_transonic_relax


# FF-H1384 (R3T-D, 2026-11-27): the transonic pressure-equation relaxation for every module of the
# isothermalFluid family. The high-speed package in build() (highSpeedFluid) is gated on the module
# 'fluid' only, so a transonic case solved by multicomponentFluid (species on), isothermalFluid
# (energy off) or XiFluid wrote no `equations p` entry and kept the density relaxation. These modules
# derive from isothermalFluid (multicomponentFluid.H:77, XiFluid.H:143, fluid.H:70) and run the same
# transonic pressure equation: pEqn.relax() "to ensure diagonal-dominance" (isothermalFluid/
# correctPressure.C:140-141) and p_rghEqn.relax() (correctBuoyantPressure.C:155). Without an entry
# fvMatrix::relaxationFactor() returns 0 (fvMatrix.C:578-599) and relax(0) returns at once
# (fvMatrix.C:605-608). The v13 transonic multicomponentFluid tutorial simplifiedSiwek relaxes every
# equation at 1 (system/fvSolution: equations ".*" 1, fields ".*" 1, so no density relaxation).
# This tail writes the same entries the 'fluid' package writes (p 1, pFinal 1 when transient, no
# rho / rhoFinal field factor) and mirrors them onto p_rgh when the case solves p_rgh (FF-H1369).
# An entry already present (the 'fluid' package, a user override) wins. The steady SIMPLEC half of
# the package stays 'fluid'-only (bisected on squareBend, a 'fluid' tutorial).
ISOTHERMAL_FLUID_FAMILY_TRANSONIC = frozenset({'isothermalFluid', 'multicomponentFluid', 'XiFluid'})
_build_before_isothermal_family_transonic_relax = FvSolution.build


def _build_isothermal_family_transonic_relax(self):
    result = _build_before_isothermal_family_transonic_relax(self)
    try:
        data = self._data
        rf = data.get('relaxationFactors') if isinstance(data, dict) else None
        eqs = rf.get('equations') if isinstance(rf, dict) else None
        if isinstance(eqs, dict) and self._region.isFluid() and self._transonicPressure():
            from foamflow.openfoam.v13_support import active_module
            if active_module() in ISOTHERMAL_FLUID_FAMILY_TRANSONIC:
                transient = GeneralDB.isTimeTransient()
                entries = [('p', '1')] + ([('pFinal', '1')] if transient else [])
                from foamflow.openfoam.v13.pressure_formulation import solves_p_rgh
                if solves_p_rgh(db=self._db):
                    entries += [('p_rgh', '1')] + ([('p_rghFinal', '1')] if transient else [])
                for name, value in entries:
                    eqs.setdefault(name, value)
                fields = rf.get('fields')
                user_rho = any(o.get('field') == 'rho' for o in NumericalDB.iterRelaxationOverrides(self._db))
                if isinstance(fields, dict) and not user_rho:
                    for name in ('rho', 'rhoFinal'):
                        fields.pop(name, None)
    except Exception as exc:
        writer_fault('fv_solution._build_isothermal_family_transonic_relax', exc)
    return result


_build_isothermal_family_transonic_relax.__wrapped__ = _build_before_isothermal_family_transonic_relax
FvSolution.build = _build_isothermal_family_transonic_relax


# --------------------------------------------------------------------------- #
# MRMP (FF-0841): the multiphase numerics are per region. v13 reads the alpha / MULES
# controls and the region PIMPLE from system/<region>/fvSolution (every multi-region
# tutorial carries its own), so they are stored under regions/region/multiphase/numerics
# (NumericalDB.multiphaseNumericsXPath). The path constants above keep their old
# /numericalConditions/multiphase spelling as keys (the user-set markers are keyed on
# them); _mp() turns one into the path of the region whose fvSolution is written
# (`rname`; outside a region build: the sole region, else the first multiphase region,
# the region the old project-wide block stood for).
# --------------------------------------------------------------------------- #
_OLD_MULTIPHASE_NUMERICS = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase'


def _mpDefaultRegion(db=None) -> str:
    from foamflow.coredb import coredb
    db = db if db is not None else coredb.CoreDB()
    regions = list(db.getRegions() or [''])
    if len(regions) <= 1:
        return regions[0]
    multiphase = RegionDB.multiphaseRegions(db)
    return multiphase[0] if multiphase else regions[0]


def _mp(xpath, rname=None):
    """The per-region path of an old /numericalConditions/multiphase path (other paths unchanged)."""
    if not isinstance(xpath, str) or not xpath.startswith(_OLD_MULTIPHASE_NUMERICS + '/'):
        return xpath
    # MRMP lane Z: the coredb alias is gone, so a single-region case
    # reads its one region's own path too (below)
    return NumericalDB.multiphaseNumericsXPath(rname if rname is not None else _mpDefaultRegion()) + xpath[len(_OLD_MULTIPHASE_NUMERICS):]


def _pbeOn(rname, db) -> bool:
    """The region's population balance switch (regions/region/multiphase/populationBalanceEnabled)."""
    return bool(rname is not None and RegionDB.isPopulationBalanceOn(rname, db))


def _caseEuler() -> bool:
    """MRMP (FF-0841): the case-wide 'is any region multiphaseEuler' of a caller without a region.
    A single-region case asks its command (is_multiphase_euler()), a multi-region case its regions."""
    from foamflow.coredb.coredb import CoreDB
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    if len(CoreDB().getRegions() or ['']) <= 1:
        return is_multiphase_euler()
    return ModelsDB.anyEulerEulerRegion()


def _regionCount() -> int:
    """Regions in the store; 1 without a store (writer doubles built on a bare FvSolution)."""
    try:
        from foamflow.coredb import coredb
        return len(coredb.CoreDB().getRegions() or [''])
    except Exception:  # noqa: BLE001 - no store: a single-region double
        return 1


def _mpx(rname) -> str:
    """MRMP (FF-0841): the multiphase numerics prefix of region ``rname``: the case path in a
    single-region case (the store aliases it to the one region), the region's own path otherwise."""
    # MRMP lane Z: the coredb alias is gone, so a single-region case
    # reads its one region's own path too
    return NumericalDB.multiphaseNumericsXPath(rname if rname is not None else _mpDefaultRegion())


# MRMP lane B: an FvSolution built without __init__ (test doubles) is a single-region writer.
FvSolution._rname = None


# AB1-D1 (2026-12-04): the frozen-stage switches a structural case reads in its PIMPLE dict (conditions_rules
# STRUCTURAL_ROWS: foamRun.C:136-186, fluidSolutionControl.C:47-49, solidDisplacement.C:169-237), written only when
# the case states them (tri-state, as the fluid block); thermophysics only with thermal stress on, the one case
# where solidDisplacement solves the energy equation it gates.
def _with_structural_switches(writer, block: dict) -> dict:
    from foamflow.commands.numerics.conditions_rules import (
        STRUCTURAL_ROWS, STRUCTURAL_THERMAL_STRESS_ROWS, structural_thermal_stress)
    keys = STRUCTURAL_ROWS + (STRUCTURAL_THERMAL_STRESS_ROWS if structural_thermal_stress(writer._db) else ())
    for key in keys:
        value = writer._solutionControl(key)
        if value is not None:
            block[key] = value
    return block


# ---- FF-0769: a structural solid region of a multi-region case ---------------------------------------------------
# The region's PIMPLE block reads its own numerics (/regions/region/structural/numerics) and its own switches; a
# single-region case keeps /numericalConditions/structuralSolid and the case solutionControls (unchanged bytes).
# Appended so no register-cited line moves.
def _structural_region(writer):
    """The region name when ``writer`` is the fvSolution of a structural region of a multi-region case, else None."""
    rname = getattr(writer, '_rname', None)
    if rname is None:
        return None
    from foamflow.coredb.structural_db import StructuralDB
    try:
        if len(writer._db.getRegions()) > 1 and writer._db.exists(StructuralDB.regionXPath(rname) + '/analysisType'):
            return rname
    except (LookupError, AttributeError):
        pass
    return None


def _structural_numerics_xpath(writer) -> str:
    rname = _structural_region(writer)
    if rname is None:
        return NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/structuralSolid'
    from foamflow.coredb.structural_db import StructuralDB
    return StructuralDB.regionNumericsXPath(rname)


_with_structural_switches_case = _with_structural_switches


def _with_structural_switches(writer, block: dict) -> dict:  # noqa: F811 - FF-0769: the region switches
    """AB1-D1 per region: flow / models always offered, thermophysics only with the region's thermal stress on
    (solidDisplacement.C:169-175); a switch is written only when stated (tri-state)."""
    rname = _structural_region(writer)
    if rname is None:
        return _with_structural_switches_case(writer, block)
    from foamflow.commands.numerics.conditions_rules import STRUCTURAL_ROWS, STRUCTURAL_THERMAL_STRESS_ROWS
    from foamflow.coredb.structural_db import StructuralDB
    numerics = StructuralDB.regionNumerics(rname, writer._db)
    keys = STRUCTURAL_ROWS + (STRUCTURAL_THERMAL_STRESS_ROWS
                              if StructuralDB.isThermalStressEnabled(rname, writer._db) else ())
    for key in keys:
        if numerics.get(key) is not None:
            block[key] = numerics[key]
    return block


_with_structural_switches.__wrapped__ = _with_structural_switches_case


# ---- FF-0769 (A2_NEEDS item 4): a structural region's own D linear solver ----------------------------------------
# A structural region of a multi-region case with /regions/region/structural/numerics/linearSolverD/solver set gets
# that solver in its system/<region>/fvSolution; the same reader as the case group (_with_authored_d_solver and the
# _read_solver_config chain) reads it, through a view of the store that answers the case group's xpaths from the
# region element. No region solver = the case linearSolvers/D, as before. Appended so no register-cited line moves.
_CASE_D_SOLVER_XPATH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/linearSolvers/D'


class _RegionDSolverView:
    """``db`` with /numericalConditions/linearSolvers/D[/...] read from ``target`` (the region's linearSolverD)."""

    def __init__(self, db, target):
        self._ff0769_db = db
        self._ff0769_target = target

    def _ff0769_map(self, xpath):
        if isinstance(xpath, str) and (xpath == _CASE_D_SOLVER_XPATH or xpath.startswith(_CASE_D_SOLVER_XPATH + '/')):
            return self._ff0769_target + xpath[len(_CASE_D_SOLVER_XPATH):]
        return xpath

    def getValue(self, xpath, *args, **kwargs):
        return self._ff0769_db.getValue(self._ff0769_map(xpath), *args, **kwargs)

    def exists(self, xpath, *args, **kwargs):
        return self._ff0769_db.exists(self._ff0769_map(xpath), *args, **kwargs)

    def getAttribute(self, xpath, *args, **kwargs):
        return self._ff0769_db.getAttribute(self._ff0769_map(xpath), *args, **kwargs)

    def getElement(self, xpath, *args, **kwargs):
        return self._ff0769_db.getElement(self._ff0769_map(xpath), *args, **kwargs)

    def getElements(self, xpath, *args, **kwargs):
        return self._ff0769_db.getElements(self._ff0769_map(xpath), *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._ff0769_db, name)


_with_authored_d_solver_case = _with_authored_d_solver


def _with_authored_d_solver(writer):  # noqa: F811 - FF-0769: the region's own D solver
    rname = _structural_region(writer)
    if rname is None:
        return _with_authored_d_solver_case(writer)
    from foamflow.coredb.structural_db import StructuralDB
    target = StructuralDB.regionLinearSolverDXPath(rname)
    if not _optional_text(writer._db, target + '/solver'):
        return _with_authored_d_solver_case(writer)
    db = writer._db
    writer._db = _RegionDSolverView(db, target)
    try:
        return _with_authored_d_solver_case(writer)
    finally:
        writer._db = db


_with_authored_d_solver.__wrapped__ = _with_authored_d_solver_case

# ---- FF-0956 (GW.7 AC, 2026-12-10): has the region a dynamic mesh? From the model only. ----------------------------
def _dynamic_mesh_dict_from_model(rname) -> bool:
    """True when the dynamicMeshDict the case generator writes for ``rname`` has content: the
    writer's own build from CoreDB (foamflow/openfoam/constant/dynamic_mesh_dict.py DynamicMeshDict,
    the object case_generator.py appends per region), so this answer and the file never disagree.
    Replaces the read of the tutorial corpus' gui_input_plan.json (a test file a product writer must
    not depend on)."""
    from foamflow.openfoam.constant.dynamic_mesh_dict import DynamicMeshDict
    return bool(DynamicMeshDict(rname or '').build()._data)


# GW.7 AC (ac3 #3): a `<field>Final` whose solver override leaves GAMG (p_rgh on GAMG,
# p_rghFinal on PCG) kept the base solve's GAMG-only top-level keys. v13 reads them only in
# GAMGSolver (GAMGSolver.C:297-315) and GAMGAgglomeration (GAMGAgglomeration.C:245-403,
# pairGAMGAgglomeration.C:46); a PCG/smoothSolver entry never reads them, so they were noise in
# the written dictionary. The smoother was already dropped by _final_corrector. A key the user
# restated at top level in the final block stays. Defined at the end of the module so no cited
# line above moves.
_GAMG_SOLVER_ONLY_KEYS = (
    'cacheAgglomeration', 'nPreSweeps', 'preSweepsLevelMultiplier', 'maxPreSweeps',
    'nPostSweeps', 'postSweepsLevelMultiplier', 'maxPostSweeps', 'nFinestSweeps',
    'interpolateCorrection', 'scaleCorrection', 'directSolveCoarsest',
    'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels', 'processorAgglomerator',
    'nAgglomeratingCells')

_final_corrector_keeping_gamg_keys = _final_corrector


def _final_corrector(config, overrides=None):  # noqa: F811
    final = _final_corrector_keeping_gamg_keys(config, overrides)
    if (not isinstance(final, dict) or final is config
            or final.get('solver') == 'GAMG' or not isinstance(config, dict)
            or config.get('solver') != 'GAMG'):
        return final
    restated = {k for k, v in (overrides or {}).items()
                if v not in (None, '') and k not in _FINAL_GAMG_KEYS}
    for key in _GAMG_SOLVER_ONLY_KEYS:
        if key not in restated:
            final.pop(key, None)
    return final


# ---- GW.7 n1 (2026-12-10): a region's own linear solvers (regions/region/numerics/linearSolvers) win over the case's
# in its fvSolution; v13 reads `solvers` per region. region_linear_solvers.py holds the store view and the rules.
_build_before_region_solvers = FvSolution.build


def _build_with_region_solvers(self):
    """`build`, reading the linear-solver groups the region states itself (none: unchanged)."""
    from .region_linear_solvers import structural_energy, use_region_solvers
    use_region_solvers(self)
    result = _build_before_region_solvers(self)
    structural_energy(self)
    return result


FvSolution.build = _build_with_region_solvers


# ---- GW.7 PF-5 / PF-1 (2026-12-11): alphaApplyPrevCorr and the dense carrier's max. End of file: no line above moves.
def _previous_correction_entry(writer) -> dict:
    """``alphaApplyPrevCorr yes`` when the user asked for it and v13 reads it: a twoPhaseSolver
    module (twoPhaseSolver.C:65-66, default false) with MULESCorr on (alphaPredictor.C:134, 167, 293)."""
    from foamflow.commands.numerics.conditions_rules import PREVIOUS_CORRECTION_MODULES
    from foamflow.openfoam.solver import findSolver
    if writer._readMultiphaseValue('alphaApplyPrevCorr') != 'true':
        return {}
    if writer._readMultiphaseValue('useSemiImplicitMules') != 'true':
        return {}
    if getattr(findSolver(writer._rname), 'solver_module', None) not in PREVIOUS_CORRECTION_MODULES:
        return {}
    return {'alphaApplyPrevCorr': 'yes'}


def _dense_carrier_max(writer):
    """``max`` of the dense carrier: the largest particle volume fraction, so the carrier fraction is
    held at or above 1 - max (incompressibleDenseParticleFluid.C:188-191, 228; mandatory in v13, no
    default). 0.99, as always written, while the user sets none."""
    xpath = '/numericalConditions/solutionControls/maxParticleVolumeFraction'
    value = writer._db.getValue(xpath) if writer._db.exists(xpath) else None
    return str(value).strip() if value is not None and str(value).strip() else 0.99


# ---- GW.7 PF-26 (2026-12-11): relaxationFactors.equations "ILambda.*" of the fvDOM rays. End of file: no line above
# moves. The pattern also matches ILambda_*Final (fvMatrix.C relaxationFactor), so one factor covers every iteration.
# Blank writes nothing; a Relaxation Overrides row of the same name keeps its value.
_RADIATION_FACTOR = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/underRelaxationFactors/radiation'
_with_radiation_intensity_control_before_pf26 = _with_radiation_intensity_control


def _with_radiation_intensity_control(writer, data):  # noqa: F811
    _with_radiation_intensity_control_before_pf26(writer, data)
    db = writer._db
    factor = _optional_text(db, _RADIATION_FACTOR)
    equations = (data.get('relaxationFactors') or {}).get('equations')
    if not factor or not isinstance(equations, dict) or not writer._region.isFluid():
        return
    if ModelsDB.isEnergyModelOn(db) and ModelsDB.getRadiationModel(db) == RadiationModel.FVDOM:
        equations.setdefault('"ILambda.*"', factor)


_with_radiation_intensity_control.__wrapped__ = _with_radiation_intensity_control_before_pf26


# ---- GW.7 PF-29 (2026-12-11): a Film numerics row equal to the block the film writer states itself ("alpha.*",
# "(U|e).*": PBiCGStab DILU 1e-10 relTol 0, all v13 film cases) adds no exact-name twin beside it.
def _drop_film_twins(solvers):
    import re

    def text(block):
        out = {}
        for key, value in block.items():
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                out[key] = str(value)
        return out
    for name in ('alpha', 'U', 'e'):
        group = next((k for k in solvers if k.startswith('"') and re.fullmatch(k.strip('"'), name)), None)
        if name in solvers and group and text(solvers[name]) == text(solvers[group]):
            solvers.pop(name)


# ---- GW.7 PF-30 (2026-12-11): a solid region's residualControl names the energy field the solid solves, and nothing
# else. v13 gives every region its own PIMPLE control (pimpleMultiRegionControl.C:73-80, criteriaSatisfied :147-163)
# which reads residualControl (singleRegionConvergenceControl.C:41-85) and checks only the fields the region solved,
# so the `h` written for a solid that solves e was never checked (circuitBoardCooling/system/baffle3D: e 1e-4).
_drop_unsolved_field_controls_before_pf30 = _drop_unsolved_field_controls


def _drop_unsolved_field_controls(writer, data):  # noqa: F811
    _drop_unsolved_field_controls_before_pf30(writer, data)
    region = getattr(writer, '_region', None)
    if region is None or not region.isSolid():
        return
    for algo_key in ('PIMPLE', 'SIMPLE'):
        algo = data.get(algo_key)
        rc = algo.get('residualControl') if isinstance(algo, dict) else None
        if not isinstance(rc, dict):
            continue
        energy = rc.get('h', rc.get('e'))
        kept = {} if energy is None else {'e' if _solid_energy_is_internal(writer._rname) else 'h': energy}
        if 'scalar' in rc:
            kept['scalar'] = rc['scalar']  # this region's user scalars, renamed later
        rc.clear()
        rc.update(kept)
        if not rc:
            algo.pop('residualControl')


_drop_unsolved_field_controls.__wrapped__ = _drop_unsolved_field_controls_before_pf30


def _solid_energy_is_internal(rname) -> bool:
    from foamflow.openfoam.constant.thermophysical_properties import _constructSolid
    from foamflow.openfoam.v13.absolute_energy import is_internal
    try:
        return is_internal((_constructSolid(rname).get('thermoType') or {}).get('energy', 'sensibleInternalEnergy'))
    except (LookupError, ValueError, TypeError) as exc:
        writer_fault('fv_solution._solid_energy_is_internal', exc)
        return True


# ---- GW.7 PF-30, transient half (2026-12-11): outerCorrectorResidualControl names the energy the region solves -----
# v13 ends the outer loop early only when every region's criteria are met (pimpleMultiRegionControl.C:169-178), and a
# region whose entries name no field it solved never meets them (singleRegionCorrectorConvergenceControl.C:164-226,
# `checked && achieved`). A solid solves one equation, thermo.he() (solid.C:171-188), and was given `h` while it solves
# e, next to U, p, rho and the turbulence fields: the loop of such a case always ran to nOuterCorrectors. A fluid
# region that solves e gets the same name its residualControl has (_tidy_controls). An authored entry that names the
# region's energy, as a word or a pattern, is kept as written.
_drop_unsolved_field_controls_before_pf30b = _drop_unsolved_field_controls


def _drop_unsolved_field_controls(writer, data):  # noqa: F811
    _drop_unsolved_field_controls_before_pf30b(writer, data)
    region = getattr(writer, '_region', None)
    algo = data.get('PIMPLE')
    outer = algo.get('outerCorrectorResidualControl') if isinstance(algo, dict) else None
    if region is None or not isinstance(outer, dict):
        return
    solid = region.isSolid()
    if not solid and not region.isFluid():
        return
    internal = (_solid_energy_is_internal if solid else _energy_is_internal)(writer._rname)
    energy, other = ('e', 'h') if internal else ('h', 'e')
    if other in outer and not any(_names_field(key, energy) for key in outer):
        renamed = {energy if key == other else key: value for key, value in outer.items()}
        outer.clear()
        outer.update(renamed)
    if not solid:
        return
    solved = [energy] + _user_scalar_control_names(writer._db, writer._rname)
    for key, value in list(outer.items()):
        off = isinstance(value, dict) and _is_zero(value.get('tolerance')) and _is_zero(value.get('relTol'))
        if off or not any(_names_field(key, name) for name in solved):
            outer.pop(key)
    if not outer:
        algo.pop('outerCorrectorResidualControl')


_drop_unsolved_field_controls.__wrapped__ = _drop_unsolved_field_controls_before_pf30b


def _names_field(key, name) -> bool:
    """Whether a fvSolution key names this field: a plain word, or a quoted pattern that matches all of it."""
    import re
    key = str(key)
    if not key.startswith('"'):
        return key == name
    try:
        return re.fullmatch(key.strip('"'), name) is not None
    except re.error:
        return False


# GW.7 PF-34: the population balance's own solver block. v13 reads nCorrectors and tolerance without a default
# (populationBalanceModel.C:1362-1368), scale with default true (velocityGroup.C:232) and solveOnFinalIterOnly with
# default false (populationBalanceModelI.H:86). The first two start at 1 and 1e-4, as every v13 tutorial states them.
PBE_SOLVER_DEFAULTS = {'nCorrectors': '1', 'tolerance': '1e-4', 'scale': 'true', 'solveOnFinalIterOnly': 'false'}


def _pbeSolverControls(db, pbe_xpath) -> dict:
    out = {}
    for key, default in PBE_SOLVER_DEFAULTS.items():
        xp = f'{pbe_xpath}/{key}'
        out[key] = ((db.getValue(xp) if db.exists(xp) else '') or '').strip() or default
    out['nCorrectors'] = int(out['nCorrectors'])
    return out


# FF-0975 (GW.7 pf, 2026-12-12; abe33 replay 73 f38): a Relaxation Overrides row lost to the page's Scalar factor.
# build applies the rows (_applyRelaxationOverrides) and only afterwards _tidy_controls -> scalar_transport.
# apply_to_relaxation copies equations.scalar / scalarFinal onto every field-scheme scalar by name, so the row
# 'flueGas 1' was overwritten with 0.7; a pattern row ('".*" 1') was shadowed the same way, because v13 reads
# exact keywords before patterns (dictionary.C lookupEntryPtr: hashedEntries_ first, then patternEntries_).
# Only the keys that copy set or changed are judged: an exact row puts its own value back, a pattern row that
# fully matches the key removes the copied exact key so the row applies. Everything else stays as built.
def _userRelaxationRowsWin(writer, rf, before):
    import re
    eqs = rf.get('equations') if isinstance(rf, dict) else None
    if not isinstance(eqs, dict):
        return
    copied = [k for k, v in eqs.items() if k not in ('scalar', 'scalarFinal') and (k not in before or before[k] != v)]
    if not copied:
        return
    for override in NumericalDB.iterRelaxationOverrides(writer._db):
        field, target = override['field'], override['target']
        if not field or target == 'fields' or (target == 'auto' and field in ('p', 'p_rgh', 'rho')):
            continue
        if target not in ('auto', 'equations'):
            continue
        for key, value in ((_relaxation_key(field), override['factor']),
                           (_relaxation_key(field, final=True), override['finalFactor'])):
            if not value:
                continue
            if key in copied:
                eqs[key] = value
            elif len(key) >= 2 and key[0] == '"' and key[-1] == '"':
                try:
                    pattern = re.compile(key[1:-1])
                except re.error:
                    continue
                for name in [k for k in copied if k in eqs and pattern.fullmatch(k)]:
                    if name in before:
                        eqs[name] = before[name]
                    else:
                        eqs.pop(name)


# ---- FF-1114c (R11.14 lane C, 2026-12-15): the run stop of a solidDisplacement case, PIMPLE residualControl D -------
# beamEndLoad ran all 10,000 iterations at a D residual of 1e-10: FoamFlow wrote no residualControl for the structural
# module, so the run could not stop on convergence. v13 foamRun builds pimpleSingleRegionControl (foamRun.C:113) whose
# run() calls convergenceControl::endIfConverged (pimpleSingleRegionControl.C:106-113, convergenceControl.C:109-129);
# the criteria are read from PIMPLE.residualControl, one absolute value per solved field
# (singleRegionConvergenceControl.C:41-75), so `residualControl { D <tol>; }` ends the run once D's initial residual is
# below it. foamMultiRun reads the same dict per region (pimpleMultiRegionControl.C:73-80, 248-262). Not the `D` key of
# the PIMPLE dict itself, which is the per-step corrector tolerance (solidDisplacement.C:59, correctorTolerance); both
# are written when stated. v13 has no default: empty or 0 writes nothing. A transient case writes it only with "Use
# Criteria in Transient Run" ticked (NUM-D3, the same rule as every other criterion). Applied after every other build
# pass (the solid-region tidy keeps only the energy entry), so it is appended last.
_RUN_STOP_D_XPATH = NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/D'


def run_stop_d_value(writer) -> str:
    """The run-stop D residual this writer's case or structural region states ('' = none)."""
    db = writer._db
    rname = _structural_region(writer)
    if rname is not None:
        from foamflow.coredb.structural_db import StructuralDB
        xpath = StructuralDB.regionNumericsXPath(rname) + '/residualControlD'
    else:
        xpath = _RUN_STOP_D_XPATH
    text = _optional_text(db, xpath)
    if not text or _is_zero(text):
        return ''
    return text


def _with_run_stop_d(writer):
    data = writer._data
    if not isinstance(data, dict) or not is_structural_solid(writer._rname):
        return
    algo = data.get('PIMPLE')
    if not isinstance(algo, dict):
        return
    value = run_stop_d_value(writer)
    if not value:
        return
    if GeneralDB.isTimeTransient():
        from foamflow.openfoam.system.writers.fv_solution_writers import transient_criteria_on
        if not transient_criteria_on(writer._db):
            return
    rc = algo.get('residualControl')
    if not isinstance(rc, dict):
        rc = algo['residualControl'] = {}
    rc['D'] = value


_build_before_run_stop_d = FvSolution.build


def _build_with_run_stop_d(self):
    result = _build_before_run_stop_d(self)
    try:
        _with_run_stop_d(self)
    except Exception as exc:
        writer_fault('fv_solution._with_run_stop_d', exc, dropped=True)
    return result


_build_with_run_stop_d.__wrapped__ = _build_before_run_stop_d
FvSolution.build = _build_with_run_stop_d


# ---- FF-1119a (R11.17 v1, owner YES 2026-12-16, relaxation option A). End of file: no line above moves. -----------
# The page factors (pressure, momentum, energy, turbulence, density, volume fraction, scalar, species and their Final
# twins) come from the steady block in a steady (SIMPLE) case, as before, and from the factors the user stated in a
# transient (PIMPLE) case (NumericalDB.relaxationFactor). A factor a transient case does not state is not written:
# v13 relaxes only what fvSolution names (solution.C:142-143 defaults 0, relaxField/relaxEquation solution.C:247-268),
# so an absent entry is v13's 1, no relaxation (fluidisedBed, bubblePipe: `".*" 1` / empty). Entries the writer needs
# for other reasons stay: the `<model>:mDot` fields a phase-change model looks up (fatal without, solution.C:278-293),
# the transonic `equations p 1` top-up, Relaxation Overrides rows, a region's own energy factor, the fvDOM factor.
def _pageFactor(writer, leaf, solid=None):
    """The page factor *leaf* for this writer's region; None = not set (transient), nothing is written."""
    transient = GeneralDB.isTimeTransient()
    if transient:
        return NumericalDB.relaxationFactor(writer._db, leaf, True)
    if solid is not None and writer._region.isSolid():
        return solid
    return NumericalDB.relaxationFactor(writer._db, leaf, False)


def _dropUnsetFactors(relaxationFactors):
    """Remove the entries of factors that are not set (None) from fields / equations."""
    if not isinstance(relaxationFactors, dict):
        return
    for bucket in ('fields', 'equations'):
        block = relaxationFactors.get(bucket)
        if isinstance(block, dict):
            for key in [k for k, v in block.items() if v is None]:
                base = _finalBase(key)
                if base is not None and block.get(base) is not None:
                    # A stated factor whose Final twin is not set: v13 falls back to the stated factor on the final
                    # iteration (fvMatrix.C:578-598, GeometricField.C:1588-1607), so the unset Final is written as 1,
                    # the unrelaxed final sweep the page promises.
                    block[key] = '1'
                else:
                    block.pop(key)


def _finalBase(key):
    """'pFinal' -> 'p', '"(k|epsilon)Final"' -> '"(k|epsilon)"'; None when *key* is not a Final entry."""
    if key.endswith('Final"'):
        return key[:-len('Final"')] + '"'
    if key.endswith('Final'):
        return key[:-len('Final')]
    return None


def _dropEmptyRelaxation(data):
    """A transient case that states no factor writes no relaxationFactors (nor an empty fields/equations)."""
    if not isinstance(data, dict):
        return
    rf = data.get('relaxationFactors')
    if not isinstance(rf, dict):
        return
    _dropUnsetFactors(rf)
    for bucket in ('fields', 'equations'):
        if bucket in rf and isinstance(rf[bucket], dict) and not rf[bucket]:
            rf.pop(bucket)
    if not rf:
        data.pop('relaxationFactors')


_build_before_ff1119a = FvSolution.build


def _build_ff1119a(self):
    result = _build_before_ff1119a(self)
    try:
        _eulerPhaseFactors(self, self._data)  # FF-1119n
    except Exception as exc:  # noqa: BLE001 - the keys stay as built
        writer_fault('fv_solution._eulerPhaseFactors', exc)
    try:
        _dropEmptyRelaxation(self._data)
        _transientUnitEquations(self, self._data)  # FF-1119a owner choice A
    except Exception as exc:  # noqa: BLE001 - the tidy is cosmetic; the built dict stays as it is
        writer_fault('fv_solution._dropEmptyRelaxation', exc)
    return result


_build_ff1119a.__wrapped__ = _build_before_ff1119a
FvSolution.build = _build_ff1119a


# ---- FF-1119a owner choice A (2026-12-16) and FF-1119n (R11.17 v1). End of file: no line above moves. -------------
# A transient case that states no factor writes `relaxationFactors { equations { ".*" 1; } }`, as 94 of v13's 216
# PIMPLE/PISO tutorials do (fluidisedBed, ...). `1` is not the same as no entry: fvMatrix::relax(1) still makes the
# matrix diagonally dominant (fvMatrix.C:709-712); test_25_fluidisedBed stops at step 62 without it. The pattern is
# put first: v13 tries a dictionary's patterns from the last one inserted (dictionary.C lookup of patternEntries_),
# so every other entry (a stated factor, an override row, the transonic `p 1`) keeps precedence. Fields stay absent.
_UNIT_EQUATIONS = '".*"'
_TURB_NAMES = '(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R|v2|f|km|kl|kt|epsilonm)'


def _transientUnitEquations(writer, data):
    if not isinstance(data, dict) or not GeneralDB.isTimeTransient():
        return
    from foamflow.coredb.write_switches import isOn
    if not isOn(writer._db, 'relaxationFactors'):
        return
    from foamflow.commands.numerics.conditions_rules import URF
    if any(NumericalDB.transientRelaxationFactor(writer._db, leaf) for _control, leaf, _label in URF):
        return  # the user states factors: only those (and their Final twins) are written
    rf = data.setdefault('relaxationFactors', {})
    eqs = rf.get('equations') or {}
    if _UNIT_EQUATIONS not in eqs:
        rf['equations'] = {_UNIT_EQUATIONS: '1', **eqs}


def _eulerPhaseFactors(writer, data):
    r"""FF-1119n: multiphaseEuler solves U.<phase>, k.<phase>, epsilon.<phase>...; the plain `U` and
    `"(k|epsilon|...)"` keys match none of them (an exact keyword, a full-match pattern: dictionary.C), so the page's
    Momentum and Turbulence factors had no effect. They are written as `"U(|\..*)"` / `"<turb>(|\..*)"` (and the
    Final twins), the form the energy factors already use (`"h(|\..*)"`)."""
    rf = data.get('relaxationFactors') if isinstance(data, dict) else None
    eqs = rf.get('equations') if isinstance(rf, dict) else None
    if not isinstance(eqs, dict):
        return
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    if not is_multiphase_euler(rname=writer._rname):
        return
    renames = {
        'U': r'"U(|\..*)"', 'UFinal': r'"U(|\..*)Final"',
        f'"{_TURB_NAMES}"': rf'"{_TURB_NAMES}(|\..*)"', f'"{_TURB_NAMES}Final"': rf'"{_TURB_NAMES}(|\..*)Final"',
    }
    if not any(k in eqs for k in renames):
        return
    rf['equations'] = {renames.get(k, k): v for k, v in eqs.items()}
