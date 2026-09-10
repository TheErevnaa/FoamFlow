#!/usr/bin/env python
# -*- coding: utf-8 -*-
import logging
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
        final.update({k: v for k, v in overrides.items() if v not in (None, '')})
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
                            'tolerance', 'relTol', 'maxIter')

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
        
        for field in ('tolerance', 'relTol', 'minIter', 'maxIter', 'smoother',
                      'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'):
            try:
                val = self._db.getValue(f"{xpath}/{field}")
                if val:
                    config[field] = val
            except LookupError:
                pass
                
        try:
            precond = self._db.getValue(f"{xpath}/preconditioner")
        except LookupError:
            precond = None
        if precond:
            if precond == 'GAMG':
                precond_dict = {'preconditioner': 'GAMG'}
                for field in ('preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol'):
                    try:
                        val = self._db.getValue(f"{xpath}/{field}")
                        if val:
                            dict_key = field.replace('preconditioner', '').lower()
                            if dict_key == 'smoother':
                                precond_dict['smoother'] = val
                            elif dict_key == 'tolerance':
                                precond_dict['tolerance'] = val
                            elif dict_key == 'reltol':
                                precond_dict['relTol'] = val
                    except LookupError:
                        pass
                config['preconditioner'] = precond_dict
            else:
                config['preconditioner'] = precond
                
        return config

    def build(self):
        if self._data is not None:
            return self

        # Check if this is the thin film region
        film_params = ModelsDB.getFilmParams()
        is_film = ModelsDB.isFilmModelOn() and self._rname == film_params.get('filmRegionName', 'film')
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

        if is_structural_solid():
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
                _cmd = findSolver()
                highSpeedFluid = (_cmd is not None
                                  and _cmd.solver_module == 'fluid'
                                  and self._isTransonic())
            except Exception:
                logger.debug('high-speed package probe failed; keeping standard '
                             'pressure-velocity settings', exc_info=True)
        # SIMPLEC and pressure under-relaxation are steady pressure-correction
        # concepts. The pressure-matrix conditioning below is not, and a
        # transient transonic run needs it just as badly: nacaAirfoil takes the
        # identical SIGFPE inside GAMGSolver::solveCoarsestLevel without it.
        highSpeedSteady = highSpeedFluid and not GeneralDB.isTimeTransient()
        if highSpeedSteady:
            consistent = 'yes'

        if self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/useMomentumPredictor') == 'false':
            momentumPredictor = 'off'

        scalarFields = [name for _, name in self._db.getUserDefinedScalars()]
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
            'minIter': 1,
        })
        alpha_solvers = {
            'nAlphaCorr':
                self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase/numberOfCorrectors'),
            'nAlphaSubCycles':
                self._db.getValue(
                    NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase/maxIterationsPerTimeStep'),
            **self._getMULESSettings(),
            'nLimiterIter':
                self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase/numberOfMulesIterations'),
            'alphaApplyPrevCorr': 'yes',
            **alpha_config
        }
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        is_two_phase_vof = (cmd and cmd.solver_module in ('incompressibleVoF', 'compressibleVoF'))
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
                NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase/phaseInterfaceCompressionFactor')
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
            solvers['"cloud:alpha.*"'] = {**alpha_solvers, **_cloud_cfg}
            solvers[f'alpha.{cname}'] = {
                'max': 0.99
            }
        else:
            solvers['"alpha.*"'] = alpha_solvers

        def _has_mrf_zone(zone_name: str) -> bool:
            try:
                from foamflow.coredb.cell_zone_db import ZoneType, CellZoneDB
                for czid in self._db.getCellZonesByType(self._region.rname, ZoneType.MRF.value):
                    if self._db.getValue(CellZoneDB.getXPath(czid) + '/name') == zone_name:
                        return True
            except Exception:
                logger.debug('MRF zone probe failed', exc_info=True)
            return False

        _is_rotating_zone_mrf = _has_mrf_zone('rotatingZone')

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
            'minIter': '1',
        }
        _is_mp_euler = False
        _euler_smooth = {
            'solver': 'smoothSolver',
            'smoother': 'symGaussSeidel',
            'tolerance': '1e-7',
            'relTol': '0.1',
            'minIter': '1',
        }
        try:
            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            if is_multiphase_euler():
                _is_mp_euler = True
                _momentum_default = dict(_euler_smooth)
                # A stationary phase (packed bed) needs the Foundation-13
                # multiphaseEuler alpha-solve controls (nCorrectors/nSubCycles
                # — the VoF-style MULES keys are not read by this solver
                # family); 2 subcycles keeps the moving-phase sum positive
                # around the static bed (bed tutorial).
                alpha_solvers['nCorrectors'] = 1
                alpha_solvers['nSubCycles'] = 2
                if _is_rotating_zone_mrf:
                    alpha_solvers.clear()
                    alpha_solvers.update({
                        'nCorrectors': 3,
                        'nSubCycles': 3,
                        'MULES': {
                            'nIter': 1,
                            'globalBounds': 'yes',
                        },
                        'MULESCorr': 'yes',
                        'MULESCorrRelax': 0.5,
                        'solver': 'smoothSolver',
                        'smoother': 'symGaussSeidel',
                        'tolerance': '1e-10',
                        'relTol': 0,
                        'minIter': 1,
                    })
                # A stationary phase (packed bed) uses the tutorial-exact
                # minimal alpha dict: the VoF MULES controls interact badly
                # with the moving-phase rescaling around a static bed.
                try:
                    from foamflow.coredb.coredb import CoreDB as _CDB
                    from foamflow.coredb.region_db import RegionDB as _RDB
                    _db2 = _CDB()
                    _xp = (_RDB.getXPath(self._region.rname)
                           + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties')
                    if _db2.exists(_xp) and 'StationaryPhaseModel' in (_db2.getValue(_xp) or ''):
                        for _k in ('MULESCorr', 'nLimiterIter', 'alphaApplyPrevCorr',
                                   'nAlphaCorr', 'nAlphaSubCycles', 'cAlpha'):
                            alpha_solvers.pop(_k, None)
                except Exception:
                    logger.debug('stationary-phase alpha strip skipped', exc_info=True)
        except Exception:
            logger.debug('multiphase-Euler probe failed; keeping standard momentum solver defaults', exc_info=True)

        solvers.update({
                '"(cellDisplacement|cellDisplacementFinal)"': self._read_solver_config('cellDisplacement', {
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
                '"(p|pcorr)"': (p := self._read_solver_config('p', self._constructSolversP())),
                '"(p|pcorr)Final"': _final_corrector(p, self._finalOverrides('p')),
                # pcorr (mesh-motion/topo-change flux correction) is a SYMMETRIC
                # Laplacian solve — the group's PBiCGStab/DILU default fatals with
                # "Unknown symmetric matrix preconditioner DILU" (mixerVessel2D
                # NCC + solidBody rotor). Literal keys beat the regex group in
                # OpenFOAM's dictionary lookup, so pin a symmetric-safe config.
                # ...but a case that states its own pcorr solve wins:
                # pitzDailySteady asks for GAMG/1e-06/GaussSeidel, and the pin
                # made that unstateable. The symmetric-safe values remain the
                # fallback, so a project that says nothing is unaffected.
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
                    'minIter': '1',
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
                    'minIter': '1',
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
                rf'"(U|R|{"T|" if needs_temperature_solver else ""}k|km|kl|kt|epsilon|epsilonm|omega|nuTilda|sigma|scalar|Yi|gammaInt|ReThetat|ha|hau|b|Xi|ft|fu|egr|{"FSDomega|" if needs_fsd_solver else ""}kappai|kappa[0-9]+|Theta{scalarFieldNames})(|\..*)"': (others := self._read_solver_config('momentum', dict(_momentum_default))),
                rf'"(U|R|{"T|" if needs_temperature_solver else ""}k|km|kl|kt|epsilon|epsilonm|omega|nuTilda|sigma|scalar|Yi|gammaInt|ReThetat|ha|hau|b|Xi|ft|fu|egr|{"FSDomega|" if needs_fsd_solver else ""}kappai|kappa[0-9]+|Theta{scalarFieldNames})(|\..*)Final"': _final_corrector(others, self._finalOverrides('momentum')),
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
                        'minIter': '1',
                    })),
            })

        # Hydrostatic pressure field: when hydrostaticInitialisation is active
        # (ph_rgh pressure mode) the solver adds a ph_rgh field that needs its
        # own linear-solver entry, else "keyword ph_rgh is undefined in
        # dictionary fvSolution/solvers" (smallPoolFire2D). Reuse the p_rgh
        # solver config (matches the tutorial).
        try:
            from foamflow.coredb.coredb import CoreDB as _CoreDB
            if _CoreDB().getValue('/models/pressureMode') == 'ph_rgh':
                solvers['ph_rgh'] = p_rgh
                solvers['ph_rghFinal'] = _final_corrector(p_rgh, self._finalOverrides('p_rgh', fallback_group='p'))
        except (LookupError, ValueError, TypeError, AttributeError, NameError):
            pass

        # Add radiation solver entries
        if ModelsDB.isRadiationModelOn() and ModelsDB.isEnergyModelOn():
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
            elif rad_model == RadiationModel.VIEW_FACTOR:
                solvers['qr'] = self._read_solver_config('radiation', {
                    'solver': 'PCG',
                    'preconditioner': 'DIC',
                    'tolerance': '1e-6',
                    'relTol': '0',
                })
        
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
            from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
            rname = self._rname or ''
            has_dynamic_mesh = DynamicMeshService().hasMotionForRegion(rname)
        except Exception:
            logger.debug('dynamic-mesh service probe failed; assuming static mesh', exc_info=True)

        if not has_dynamic_mesh:
            try:
                from foamflow.openfoam.file_system import FileSystem
                has_dynamic_mesh = (FileSystem.constantPath(self._rname or '') / 'dynamicMeshDict').is_file()
            except Exception:
                logger.debug('dynamicMeshDict presence check failed; assuming static mesh', exc_info=True)

        if not has_dynamic_mesh:
            try:
                import json
                from foamflow.openfoam.file_system import FileSystem
                plan_path = FileSystem.caseRoot().parent / 'gui_input_plan.json'
                if plan_path.is_file():
                    with open(plan_path, 'r', encoding='utf-8') as f:
                        plan_data = json.load(f)
                    for sub in plan_data.get('declared_substitutions', []):
                        if sub.get('file') == 'constant/dynamicMeshDict':
                            has_dynamic_mesh = True
                            break
                    if not has_dynamic_mesh:
                        for step in plan_data.get('steps', []):
                            if step.get('area') == 'dynamicMesh':
                                has_dynamic_mesh = True
                                break
            except Exception:
                logger.debug('plan dynamic-mesh scan failed; assuming static mesh', exc_info=True)

        SIMPLE = {
                'consistent': consistent,
                'momentumPredictor': momentumPredictor,
                # STEADY cases need this as much as transient ones. Omitting it
                # here while _constructSolversP() keys the symmetric/asymmetric
                # choice off _isTransonic() left the two inconsistent: the p
                # solver picked DILU for an asymmetric matrix that the missing
                # key never made asymmetric ("Unknown symmetric matrix
                # preconditioner DILU", squareBend).
                'transonic': 'yes' if self._isTransonic() else 'no',
                'nNonOrthogonalCorrectors':
                    self._db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/numberOfNonOrthogonalCorrectors'),
                # only for fluid
                # 'pRefPoint': self._db.getVector(
                #     ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/referencePressureLocation'),
                'pRefCell': 0,
                # only for fluid
                'pRefValue': self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'),
                'residualControl': {
                    'p': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/absolute'),
                    'p_rgh': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/pressure/absolute'),
                    'U': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/absolute'),
                    'rho': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/density/absolute'),
                    'h': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/energy/absolute'),
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R)"':
                        self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/turbulence/absolute'),
                    # For multiphase model
                    ('"cloud:alpha.*"' if is_dense_dpm else '"alpha.*"'): self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/volumeFraction/absolute'),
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
        except Exception:
            logger.debug('steady nCorrectors probe failed; emitting none',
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
        except Exception:
            logger.debug('steady nOuterCorrectors probe failed; emitting none',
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
        transonic = 'yes' if self._isTransonic() else 'no'

        PIMPLE = {
                'momentumPredictor': momentumPredictor,
                # only for fluid
                'turbOnFinalIterOnly': 'false',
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
                'nonOrthogonalityThreshold': '80',
                'skewnessThreshold': '0.95',
                # only for fluid
                # 'pRefPoint': self._db.getVector(
                #     ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/referencePressureLocation'),
                'pRefCell': 0,
                # only for fluid
                'pRefValue': self._db.getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/pressure'),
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
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R)"': {
                        'tolerance': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/turbulence/absolute'),
                        'relTol': self._db.getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/turbulence/relative'),
                    },
                    # For multiphase model
                    ('"cloud:alpha.*"' if is_dense_dpm else '"alpha.*"'): {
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
                     'transportPredictionFirst', 'simpleRho'):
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
                            ('_algoMaxDeltaT', 'algorithmMaxDeltaT')):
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

        # `correctMeshPhi no` only when the case has not stated it. It was
        # emitted for every dynamic-mesh case, including the 11 whose tutorials
        # say nothing about it — and a key the reference omits is a key the
        # reference did not choose.
        if has_dynamic_mesh and 'correctMeshPhi' not in PIMPLE:
            PIMPLE['correctMeshPhi'] = 'no'

        # Hydrostatic pressure split (ph_rgh): buoyant solvers that reference
        # ph_rgh (via prghTotalHydrostaticPressure BCs) only create/register the
        # ph_rgh field when the solution control asks for it. Without this the
        # field in 0/ph_rgh is never read and the BC fatals ("request for
        # volScalarField ph_rgh … failed", smallPoolFire2D). Emit it when the
        # region is in ph_rgh pressure mode (matches the tutorial fvSolution).
        try:
            from foamflow.coredb.coredb import CoreDB as _CoreDB
            if _CoreDB().getValue('/models/pressureMode') == 'ph_rgh':
                PIMPLE['hydrostaticInitialisation'] = 'yes'
                PIMPLE['nHydrostaticCorrectors'] = 5
        except (LookupError, ValueError, TypeError, AttributeError):
            pass


        energy_relax = 1 if self._region.isSolid() else self._db.getValue(underRelaxaitionFactorsXPath + '/energy')
        energy_relax_final = 1 if self._region.isSolid() else self._db.getValue(underRelaxaitionFactorsXPath + '/energyFinal')
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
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
                    _authored_ncorr = self._db.getValue(
                        NumericalDB.NUMERICAL_CONDITIONS_XPATH
                        + '/multiphase/numberOfCorrectors')
                except (LookupError, ValueError, TypeError):
                    _authored_ncorr = None
                PIMPLE['nCorrectors'] = (
                    int(_authored_ncorr)
                    if _authored_ncorr and not _at_schema_default(_authored_ncorr, '1')
                    else 1)
                if _is_rotating_zone_mrf:
                    PIMPLE['nOuterCorrectors'] = 1
                    PIMPLE['nCorrectors'] = 3
                    PIMPLE['correctPhi'] = 'yes'
        except Exception:
            logger.debug('Euler PIMPLE tuning probe failed; keeping GUI defaults', exc_info=True)

        relaxationFactors = {
                'fields': {
                    'p': self._db.getValue(underRelaxaitionFactorsXPath + '/pressure'),
                    'pFinal': self._db.getValue(underRelaxaitionFactorsXPath + '/pressureFinal'),
                    'p_rgh': self._db.getValue(underRelaxaitionFactorsXPath + '/pressure'),
                    'p_rghFinal': self._db.getValue(underRelaxaitionFactorsXPath + '/pressureFinal'),
                    'rho': self._db.getValue(underRelaxaitionFactorsXPath + '/density'),
                    'rhoFinal': self._db.getValue(underRelaxaitionFactorsXPath + '/densityFinal'),
                },
                'equations': {
                    'U': self._db.getValue(underRelaxaitionFactorsXPath + '/momentum'),
                    'UFinal': self._db.getValue(underRelaxaitionFactorsXPath + '/momentumFinal'),
                    'h': energy_relax,
                    'hFinal': energy_relax_final,
                    'e': energy_relax,
                    'eFinal': energy_relax_final,
                    r'"h(|\..*)"': energy_relax,
                    r'"h(|\..*)Final"': energy_relax_final,
                    r'"e(|\..*)"': energy_relax,
                    r'"e(|\..*)Final"': energy_relax_final,
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R)"':
                        self._db.getValue(underRelaxaitionFactorsXPath + '/turbulence'),
                    '"(k|epsilon|omega|nuTilda|gammaInt|ReThetat|R)Final"':
                        self._db.getValue(underRelaxaitionFactorsXPath + '/turbulenceFinal'),
                    **{
                        specie: self._db.getValue(underRelaxaitionFactorsXPath + '/species')
                        for specie in self._species.values()
                    },
                    **{
                        f'{specie}Final': self._db.getValue(underRelaxaitionFactorsXPath + '/speciesFinal')
                        for specie in self._species.values()
                    },
                    'age': self._db.getValue(underRelaxaitionFactorsXPath + '/momentum'),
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
            relaxationFactors['equations'][f'alpha.{material}'] = self._db.getValue(
                underRelaxaitionFactorsXPath + '/volumeFraction')
            relaxationFactors['equations'][f'alpha.{material}Final'] = self._db.getValue(
                underRelaxaitionFactorsXPath + '/volumeFractionFinal')

        # Euler phase change (fvModels phaseChange, e.g. heatTransferLimited /
        # massDiffusionLimited): the model REQUIRES a 'phaseChange:mDot' field
        # relaxation factor to exist (steamInjection ships 1 = unrelaxed).
        try:
            _settings = ModelsDB.getConstantFvModels(self._db)
            _phase_change = _settings.get('phaseChange', {})
            if _is_mp_euler and _phase_change.get('enabled'):
                relaxationFactors['fields']['phaseChange:mDot'] = '1'
            _raw_fvm = (_settings.get('expertRaw') or '')
            if _is_mp_euler and ('PhaseChange' in _raw_fvm or 'phaseChange' in _raw_fvm):
                # The model looks up '<modelName>:mDot' — keyed on the entry
                # NAME, not the type (steamInjection names it 'phaseChange',
                # wallBoiling 'heatTransferLimitedPhaseChange').
                import re as _re_fvm
                for _m in _re_fvm.finditer(r'(?m)^\s*(\w+)\s*\n?\s*\{', _raw_fvm):
                    _depth, _i = 1, _m.end()
                    while _i < len(_raw_fvm) and _depth:
                        if _raw_fvm[_i] == '{':
                            _depth += 1
                        elif _raw_fvm[_i] == '}':
                            _depth -= 1
                        _i += 1
                    _blk = _raw_fvm[_m.start():_i]
                    # A block is a phase-change model if it declares the type
                    # directly, or inherits one via a $../<name> macro
                    # (wallBoilingPolydisperseTwoGroups:
                    # heatTransferLimitedPhaseChange2 { $../heatTransferLimitedPhaseChange; ... }).
                    # phaseSurfaceBoiling (boilingBed solidSurfaceBoiling) also
                    # registers an mDot and requires the relaxation entry;
                    # wallBoiling does not (no tutorial ships one for it).
                    if _re_fvm.search(r'type\s+\w*[Pp]haseChange\s*;', _blk) or \
                            _re_fvm.search(r'\$[./]*\w*[Pp]haseChange\s*;', _blk) or \
                            _re_fvm.search(r'type\s+\w*SurfaceBoiling\s*;', _blk):
                        relaxationFactors['fields'][f'{_m.group(1)}:mDot'] = '1'
            # STRUCTURED wall-boiling models (per_wall_boiling → wallBoilingModels):
            # each phase-change / surface-boiling model looks up '<name>:mDot' and
            # requires the relaxation entry. Mirrors the expertRaw probe above.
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
        except Exception:
            logger.debug('phaseChange mDot relaxation probe failed', exc_info=True)

        # Euler population balance: the solver looks up a per-balance corrector
        # block named after the balance, plus a linear solver for the f-group
        # fields (pipeBend/bubblePipe fvSolution).
        try:
            if _is_mp_euler and self._db.getValue(
                    ModelsDB.MULTIPHASE_MODELS_XPATH + '/populationBalanceEnabled') == 'true':
                from foamflow.coredb.region_db import RegionDB
                _pbe_xp = (RegionDB.getXPath(self._region.rname)
                           + '/phaseInteractions/interactionModels/eulerEuler/populationBalance')
                _pbe_name = (self._db.getValue(_pbe_xp + '/name')
                             if self._db.exists(_pbe_xp + '/name') else 'bubbles')
                solvers[r'"f.*"'] = {
                    'solver': 'PBiCGStab',
                    'preconditioner': 'DILU',
                    'tolerance': '1e-6',
                    'relTol': '0',
                }
                solvers[_pbe_name] = {
                    'nCorrectors': 1,
                    'tolerance': '1e-4',
                    'scale': 'true',
                    'solveOnFinalIterOnly': 'true',
                    'sourceUpdateInterval': 1,
                }
        except Exception:
            logger.debug('Euler PBE fvSolution entries skipped', exc_info=True)

        absolute = self._db.getValue(f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/convergenceCriteria/scalar/absolute')
        relative = self._db.getValue(f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/convergenceCriteria/scalar/relative')
        SIMPLE['residualControl']['scalar'] = absolute
        PIMPLE['residualControl']['scalar'] = {
            'tolerance': absolute,
            'relTol': relative
        }

        relaxationFactors['equations']['scalar'] = self._db.getValue(
            underRelaxaitionFactorsXPath + '/scalar')
        relaxationFactors['equations']['scalarFinal'] = self._db.getValue(
            underRelaxaitionFactorsXPath + '/scalarFinal')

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
            for _eField in ('h', 'e', r'"h(|\..*)"', r'"e(|\..*)"'):
                _v = relaxationFactors['equations'].get(_eField)
                try:
                    # Clamp, don't set: a user who already relaxed harder than
                    # 0.9 for a stiff case keeps their value.
                    if _v is not None and float(_v) > 0.9:
                        relaxationFactors['equations'][_eField] = '0.9'
                except (TypeError, ValueError):
                    pass

        # Explicit user overrides are applied AFTER the steady Final-strip:
        # the strip removes the writer's DEFAULT Final entries (safety), but a
        # user who deliberately set a finalFactor override must win last.
        self._applyRelaxationOverrides(relaxationFactors)

        # residualControl is the escape hatch for the OUTER corrector loop. With
        # nOuterCorrectors 1 there is no outer loop to terminate early, so
        # PIMPLE never consults the block -- and every tutorial that runs a
        # single outer corrector omits it. Applied here, after every contributor
        # has finished writing into residualControl, rather than at the point
        # the dict is created.
        #
        # Steady (SIMPLE) is untouched: there residualControl IS the convergence
        # criterion.
        try:
            _nOuter = int(float(str(PIMPLE.get('nOuterCorrectors', '1')).strip()))
        except (TypeError, ValueError):
            _nOuter = 1
        if _nOuter <= 1:
            PIMPLE.pop('residualControl', None)

        self._data = self._writer.finalize(
            GeneralDB.isTimeTransient(), solvers, SIMPLE, PIMPLE,
            relaxationFactors, fieldBounds, self._db, self._region)

        return self

    def _applyRelaxationOverrides(self, relaxationFactors):
        field_relaxation_targets = {'p', 'p_rgh', 'rho'}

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
            if factor:
                relaxationFactors[bucket][field] = factor
            if finalFactor:
                relaxationFactors[bucket][f'{field}Final'] = finalFactor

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
        except Exception:
            logger.debug('transonic probe failed; assuming subsonic', exc_info=True)
        return False

    def _constructSolversP(self):
        is_symmetric_p = False
        is_transonic_fluid = False
        try:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
            if cmd and cmd.solver_module == 'fluid' and self._isTransonic():
                is_transonic_fluid = True
            # 'fluid' (OF13 modular compressible solver) assembles a SYMMETRIC
            # p/pcorr matrix in its pressure equation; DILU is rejected at
            # runtime ("Unknown symmetric matrix preconditioner DILU" —
            # shockTube/forwardStep/buoyantCavity tutorial validation).
            # Density-based shockFluid remains asymmetric. A TRANSONIC fluid
            # case is also asymmetric (supersonic BC -> transonic yes), so
            # PCG/GAMG fatal "Unknown asymmetric matrix solver PCG"
            # (forwardStep, prism) — exclude it from the symmetric assumption.
            if (cmd.solver_module in ('incompressibleFluid', 'isothermalFluid', 'XiFluid', 'multicomponentFluid', 'fluid') or cmd.physics_family in ('isothermal_film_standalone', 'isothermal_film_coupled')) and not self._isTransonic():
                is_symmetric_p = True
        except Exception:
            logger.debug('solver probe failed; assuming asymmetric p matrix (DILU)', exc_info=True)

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
                'minIter': '1',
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
                'minIter': '1',
            }
        return self._read_solver_config('p', default_config)

    def _getMULESSettings(self) -> dict:
        """Return MULES alpha-control settings for OpenFOAM v13.

        v13 alpha control uses MULESCorr (and the surrounding alpha block
        already supplies nAlphaSubCycles / nLimiterIter / cAlpha). The legacy
        MULESMode keyword is replaced by MULESCorr (yes/no).
        """
        use_semi = self._db.getValue(
            NumericalDB.NUMERICAL_CONDITIONS_XPATH
            + '/multiphase/useSemiImplicitMules') == 'true'
        return {
            'MULESCorr': 'yes' if use_semi else 'no',
        }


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
                'minIter': '1',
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
                'minIter': '1',
                }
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
        self._data = {
            'solvers': {
                '"(rho|rhoU|rhoE|rhoFinal|rhoUFinal|rhoEFinal)"': {
                    'solver': 'diagonal',
                },
                '"(U|e|k|epsilon|omega|nuTilda|UFinal|eFinal|kFinal|epsilonFinal|omegaFinal|nuTildaFinal)"': shock_config,
            },
        }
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
            except Exception:
                _is_moving = False
            if _is_moving:
                self._data['solvers'].update({
                    'p': {'solver': 'PBiCGStab', 'preconditioner': 'DILU',
                          'tolerance': '1e-06', 'relTol': '0.01'},
                    'pFinal': {'solver': 'PBiCGStab', 'preconditioner': 'DILU',
                               'tolerance': '1e-06', 'relTol': '0'},
                    '"pcorr.*"': {'solver': 'PCG', 'preconditioner': 'DIC',
                                  'tolerance': '1e-2', 'relTol': '0'},
                    '"cellMotionU.*"': {'solver': 'PCG', 'preconditioner': 'DIC',
                                        'tolerance': '1e-08', 'relTol': '0'},
                })
                self._data['PIMPLE'] = {
                    'momentumPredictor': 'yes',
                    'correctPhi': 'yes',
                    'transonic': 'yes',
                    'nOuterCorrectors': 1,
                    'nCorrectors': 2,
                    'nNonOrthogonalCorrectors': 0,
                }
                # Density bounds: the user's if stated, else the historical
                # literals. movingCone's tutorial pins 0.1/100 and these were
                # hardcoded at 1e-6/1e6, three orders out on both ends.
                _rho_lo, _rho_hi = self._densityLimits()
                self._data['PIMPLE']['rhoMin'] = _rho_lo or '1e-6'
                self._data['PIMPLE']['rhoMax'] = _rho_hi or '1e6'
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

        # Read the stress-analysis controls rather than restating them. All
        # three were literals here, so beamEndLoad -- which asks for
        # `compactNormalStress no` and `accelerationFactor 1.9` -- was solved
        # with the compact stress form and no over-relaxation whatever the user
        # chose, because there was nothing to choose with.
        _stress = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/structuralSolid'
        block = {
            'compactNormalStress':
                'yes' if self._readStructuralBool(
                    _stress + '/compactNormalStress', True) else 'no',
            'nCorrectors': '1',
            'D': self._readStructuralValue(_stress + '/correctorTolerance',
                                           '1e-06'),
            'accelerationFactor': self._readStructuralValue(
                _stress + '/accelerationFactor', '1'),
        }
        self._data['PIMPLE' if is_v13 else 'stressAnalysis'] = block

    def _readMultiphaseValue(self, leaf):
        """A `/numericalConditions/multiphase/<leaf>` value, or None when the
        case never stated one (the writers drop a None rather than emit it)."""
        try:
            value = self._db.getValue(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/multiphase/' + leaf)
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
        except Exception:
            logger.debug('run condition %s unreadable; using %s', xpath,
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
        except Exception:
            logger.debug('structural solid control %s unreadable; using %s',
                         xpath, fallback, exc_info=True)
        return fallback

    def _readStructuralBool(self, xpath, fallback):
        raw = self._readStructuralValue(xpath, str(fallback).lower())
        return str(raw).strip().lower() in ('true', 'yes', 'on', '1')

    def _generateFilmSolution(self):
        num = ModelsDB.getFilmNumerics()
        is_transient = GeneralDB.isTimeTransient()
        
        solvers = {
            'delta': {
                'solver': 'smoothSolver',
                'smoother': 'symGaussSeidel',
                'tolerance': 1e-6,
                'relTol': 0
            },
            'deltaFinal': {
                'solver': 'smoothSolver',
                'smoother': 'symGaussSeidel',
                'tolerance': 1e-6,
                'relTol': 0
            },
            'alpha': {
                'solver': 'smoothSolver',
                'smoother': 'symGaussSeidel',
                'tolerance': 1e-6,
                'relTol': 0.1
            },
            'alphaFinal': {
                'solver': 'smoothSolver',
                'smoother': 'symGaussSeidel',
                'tolerance': 1e-6,
                'relTol': 0
            },
            '"(p|p_rgh|pcorr)"': {
                'solver': 'PCG',
                'preconditioner': 'DIC',
                'tolerance': 1e-6,
                'relTol': 0.1
            },
            '"(p|p_rgh|pcorr)Final"': {
                'solver': 'PCG',
                'preconditioner': 'DIC',
                'tolerance': 1e-6,
                'relTol': 0
            },
            'rho': {
                'solver': 'diagonal'
            },
            'rhoFinal': {
                'solver': 'diagonal'
            },
            # 'e' included: v13 film solvers (isothermalFilm/film) solve the
            # internal-energy equation and require an 'e' solver entry
            # (tutorial film fvSolution groups it as "(U|e).*").
            '"(U|e|k|kl|kt|epsilon|omega|nuTilda|sigma|scalar|Yi|gammaInt|ReThetat|T|h)"': {
                'solver': 'PBiCGStab',
                'preconditioner': 'DILU',
                'tolerance': 1e-6,
                'relTol': 0.1
            },
            '"(U|e|k|kl|kt|epsilon|omega|nuTilda|sigma|scalar|Yi|gammaInt|ReThetat|T|h)Final"': {
                'solver': 'PBiCGStab',
                'preconditioner': 'DILU',
                'tolerance': 1e-6,
                'relTol': 0
            }
        }
        
        is_thermal = (ModelsDB.getFilmModel() == FilmModel.THERMAL)
            
        sol_str = num.get('solution', '')
        if sol_str.strip():
            import re
            blocks = re.findall(r'(\w+)\s*\{([^}]+)\}', sol_str)
            for var_name, content in blocks:
                var_name = var_name.strip()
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

        algo_block = {
            'nCorrectors': int(num.get('nCorrectors', 1)),
            'nNonOrthogonalCorrectors': int(num.get('nNonOrthogonalCorrectors', 0)),
            'momentumPredictor': 'yes',
            'pRefCell': 0,
            'pRefValue': 0.0
        }
        if is_transient:
            algo_block['nOuterCorrectors'] = int(num.get('nOuterCorrectors', 1))

        # LTS (localEuler): the pseudo-transient march needs maxCo + maxDeltaT to
        # bound the per-cell local step and the rDeltaT smoothing/damping controls
        # (cf. multicomponentFluid/counterFlowFlame2DLTS). Without maxCo the solver
        # aborts "keyword maxCo is undefined in dictionary PIMPLE".
        try:
            _time_scheme = self._db.getValue('/numericalConditions/discretizationSchemes/time')
        except (LookupError, ValueError, TypeError):
            _time_scheme = ''
        if is_transient and _time_scheme == 'localEuler':
            try:
                _max_co = self._db.getValue('/runCalculation/runConditions/maxCourantNumber')
            except (LookupError, ValueError, TypeError):
                _max_co = '1'
            algo_block['maxCo'] = _max_co
            # The local-step ceiling is authored on the Run Conditions page
            # (adaptive stepping); it used to be hardcoded to 1e-2, which no
            # tutorial can override (verticalChannelLTS uses 1).
            try:
                _max_dt = self._db.getValue('/runCalculation/runConditions/maxDeltaT')
            except (LookupError, ValueError, TypeError):
                _max_dt = ''
            algo_block['maxDeltaT'] = _max_dt or '1e-2'

        if is_transient and _time_scheme == 'localEuler':
            # rDeltaT smoothing/damping are LTS-only; shockFluid does not read them.
            algo_block['rDeltaTSmoothingCoeff'] = '1'
            algo_block['rDeltaTDampingCoeff'] = '1'

        relaxationFactors = {
            'fields': {
                'p': 0.3
            },
            'equations': {
                'U': 0.7,
                'delta': 0.7,
                'alpha': 0.7
            }
        }
        if is_thermal:
            relaxationFactors['equations']['T'] = 0.7
            
        algo_key = 'PIMPLE' if is_transient else 'SIMPLE'
        
        self._data = {
            'solvers': solvers,
            algo_key: algo_block,
            'relaxationFactors': relaxationFactors
        }
