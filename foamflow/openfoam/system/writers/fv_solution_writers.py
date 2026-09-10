import logging

from abc import abstractmethod
from foamflow.openfoam.system.writers.base import DictWriter

logger = logging.getLogger(__name__)


def _has_volume_fraction(db) -> bool:
    """True when the case actually transports a volume fraction.

    Used to decide whether an interface-Courant bound means anything. Errs
    towards emitting the key when the model cannot be resolved, since dropping
    a control a case genuinely needs is worse than stating a redundant one.
    """
    try:
        from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
        return ModelsDB.getMultiphaseModel() != MultiphaseModel.OFF
    except Exception:
        logger.debug('multiphase probe failed; keeping maxAlphaCo',
                     exc_info=True)
        return True

class FvSolutionWriter(DictWriter):

    @abstractmethod
    def build_global_multi_region(self, db) -> dict: ...

    @abstractmethod
    def finalize(self, is_transient: bool, solvers: dict, simple: dict, pimple: dict,
                 relaxation_factors: dict, field_bounds: dict, db, region) -> dict: ...

class V13FvSolutionWriter(FvSolutionWriter):

    def build_global_multi_region(self, db) -> dict:
        from foamflow.coredb.numerical_db import NumericalDB
        return {
            'PIMPLE': {
                'nOuterCorrectors': db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/maxIterationsPerTimeStep'),
            }
        }

    def finalize(self, is_transient, solvers, simple, pimple, relaxation_factors, field_bounds, db, region):
        from foamflow.openfoam.solver import findSolver
        from foamflow.openfoam.system.writers.control_dict_writers import V13ControlDictWriter
        solver_key = findSolver()
        
        if not isinstance(solver_key, str):  # solver_key is SolverCommand
            module = solver_key.solver_module
        else:
            module = V13ControlDictWriter._SOLVER_MODULE_MAP.get(solver_key)
        if not module:
            raise NotImplementedError(f"No v13 fvSolution mapping for '{solver_key}'")

        # Pick the active algorithm block
        source_block = pimple if is_transient else simple
        
        # Build the v13 algorithm block
        algo_block = {}
        # Not gated on `is_transient` any more. v13 reads the outer-loop
        # dictionary as PIMPLE wherever the module has one — for `fluid` that
        # includes steady runs — so nOuterCorrectors is live there too, and
        # simpleRushtonMRF's tutorial asks for two of them. The steady side only
        # ever puts the key in `source_block` when the case actually chose a
        # value (see the sentinel note in fv_solution.py), so a project that
        # never touched the control still emits nothing.
        if 'nOuterCorrectors' in source_block:
            algo_block['nOuterCorrectors'] = source_block['nOuterCorrectors']

        # nCorrectors needed for both steady and transient in v13
        if 'nCorrectors' in source_block:
            algo_block['nCorrectors'] = source_block['nCorrectors']
        
        if 'nNonOrthogonalCorrectors' in source_block:
            algo_block['nNonOrthogonalCorrectors'] = source_block['nNonOrthogonalCorrectors']
            
        if 'consistent' in source_block:
            algo_block['consistent'] = source_block['consistent']

        if 'momentumPredictor' in source_block:
            algo_block['momentumPredictor'] = source_block['momentumPredictor']

        if 'transonic' in source_block:
            algo_block['transonic'] = source_block['transonic']

        if 'correctMeshPhi' in source_block:
            algo_block['correctMeshPhi'] = source_block['correctMeshPhi']

        # Tri-state solution controls (Numerical Conditions > Solution Controls).
        # Present in source_block only when the case actually states them, so
        # nothing is emitted for a project that leaves them at "default".
        for key in ('correctPhi', 'moveMeshOuterCorrectors',
                    'transportCorrectionFinal',
                    # VmDdtCorrection belongs with its two siblings, not in the
                    # multiphaseEuler block below: faceMomentum and
                    # dragCorrection carry writer fallbacks there, but this one
                    # is authored-or-nothing. Missing from BOTH lists, it was
                    # driven on the page, saved to the DB, read into
                    # source_block by fv_solution's tri-state loop — and then
                    # silently dropped here, so 19 Euler tutorials asking for
                    # `VmDdtCorrection yes` generated a file without the key.
                    'VmDdtCorrection',
                    'transportPredictionFirst', 'simpleRho',
                    'alphaSpreadMin', 'alphaSpreadMax'):
            if key in source_block:
                algo_block[key] = source_block[key]

        # Time-scale bounds the case asked to have INSIDE the algorithm block.
        # Carried under private names because source_block already holds a
        # maxCo from the run conditions (schema default 1) that most cases
        # write to controlDict instead — emitting that one here put `maxCo 1`
        # into every dictionary.
        for _private, _public in (('_algoMaxCo', 'maxCo'),
                                  ('_algoMaxDeltaT', 'maxDeltaT')):
            if source_block.get(_private) is not None:
                algo_block[_public] = source_block[_private]

        # pRefPoint and pRefCell are alternatives, never both.
        if 'pRefPoint' in source_block:
            algo_block['pRefPoint'] = source_block['pRefPoint']
        elif 'pRefCell' in source_block:
            algo_block['pRefCell'] = source_block['pRefCell']

        if 'pRefValue' in source_block:
            algo_block['pRefValue'] = source_block['pRefValue']

        # Hydrostatic pressure split (ph_rgh buoyant solvers): pass through the
        # solution-control keys that make the solver create/register ph_rgh.
        # Without them a prghTotalHydrostaticPressure BC fatals with "request for
        # volScalarField ph_rgh … failed" (smallPoolFire2D).
        for key in ('hydrostaticInitialisation', 'nHydrostaticCorrectors'):
            if key in source_block:
                algo_block[key] = source_block[key]

        # MULES interface spread/sweep passes. Set only when the case states
        # them (fv_solution reads them from the multiphase controls), so this
        # adds nothing to a project that left the fields empty.
        for key in ('nAlphaSpreadIter', 'nAlphaSweepIter'):
            if source_block.get(key) is not None:
                algo_block[key] = source_block[key]

        try:
            time_scheme = db.getValue('/numericalConditions/discretizationSchemes/time')
        except (LookupError, ValueError, TypeError, AttributeError):
            time_scheme = ''

        if is_transient and time_scheme == 'localEuler':
            for key in (
                'maxCo',
                'maxAlphaCo',
                'maxDeltaT',
                'rDeltaTSmoothingCoeff',
                'rDeltaTDampingCoeff',
                # The temperature and mass-fraction limiters belong to the same
                # local-time-stepping scheme and are read from the same block.
                'alphaTemp',
                'alphaY',
            ):
                if key not in source_block or source_block[key] is None:
                    continue
                # maxAlphaCo bounds the local time step by the INTERFACE
                # Courant number, so it means nothing without a volume-fraction
                # field. angledDuctLTS is single-phase and its tutorial says
                # nothing about it; the writer emitted it anyway.
                if key == 'maxAlphaCo' and not _has_volume_fraction(db):
                    continue
                algo_block[key] = source_block[key]
            if 'maxCo' not in algo_block:
                try:
                    algo_block['maxCo'] = db.getValue('/runCalculation/runConditions/maxCourantNumber')
                except (LookupError, ValueError, TypeError, AttributeError):
                    algo_block['maxCo'] = '1'
            if 'maxDeltaT' not in algo_block:
                # Per-case LTS local-step bound (tutorials range 1e-4 .. 1);
                # plan-authorable via /runCalculation/runConditions/maxDeltaT.
                try:
                    algo_block['maxDeltaT'] = db.getValue('/runCalculation/runConditions/maxDeltaT')
                except (LookupError, ValueError, TypeError, AttributeError):
                    algo_block['maxDeltaT'] = '1e-2'
            # No defaults for the two rDeltaT coefficients. Both are optional
            # in OpenFOAM and the tutorials treat them that way —
            # verticalChannelLTS sets a smoothing coefficient and deliberately
            # no damping one, pitzDailyLTS sets neither. Supplying a default
            # wrote a control the case never chose.

        # Residual control
        if 'residualControl' in source_block:
            res_ctrl = {}
            for k, v in source_block['residualControl'].items():
                if isinstance(v, dict):
                    res_ctrl[k] = v['tolerance']  # v13 prefers simple tolerance
                else:
                    res_ctrl[k] = v
            algo_block['residualControl'] = res_ctrl

        # Euler-Euler specific PIMPLE entries
        if module == 'multiphaseEuler':
            # Read, don't restate. These were literals, so every multiphaseEuler
            # case emitted `faceMomentum no; nEnergyCorrectors 1;
            # dragCorrection yes;` whatever its reference said — 18 cases
            # carried an nEnergyCorrectors their tutorial never mentions, and
            # LBend-class cases asking for `faceMomentum yes` got `no`.
            #
            # The value comes from source_block when the case states one (the
            # generator authors it from the tutorial's own PIMPLE block) and
            # otherwise falls back to what the writer always emitted, so no
            # existing project changes.
            # Authored-or-nothing, with no writer literal behind them. The
            # fallbacks stated `faceMomentum no; nEnergyCorrectors 1;
            # dragCorrection yes;` on every Euler case — steamInjection asks for
            # two energy correctors and got one, and 18 cases carried an
            # nEnergyCorrectors their reference never mentions. Where a
            # tutorial states a value the generator authors it; where it stays
            # silent OpenFOAM's own default applies, which is what the
            # reference case is relying on.
            for key in ('faceMomentum', 'nEnergyCorrectors', 'dragCorrection'):
                if source_block.get(key) is not None:
                    algo_block[key] = source_block[key]

        if module in ('shockFluid', 'solidDisplacement'):
            algo_key = module
        elif is_transient:
            algo_key = 'PIMPLE'
        else:
            # v13 does NOT use SIMPLE everywhere for steady runs — the block is
            # per-module. Across the v13 steady tutorials: incompressibleFluid
            # -> SIMPLE (14 cases), but `fluid` -> PIMPLE in ALL 11 cases, and
            # multicomponentFluid/solidDisplacement -> PIMPLE too. Emitting
            # SIMPLE for a compressible `fluid` case leaves its residualControl
            # unread and the run diverges (aerofoilNACA0012Steady).
            algo_key = 'SIMPLE' if module == 'incompressibleFluid' else 'PIMPLE'

        data = {
            'solvers': solvers,
            algo_key: algo_block,
            'relaxationFactors': relaxation_factors,
        }

        # potentialFoam support (fluid regions): the initializer needs a 'Phi'
        # solver entry + a 'potentialFlow' control dict (verticalChannel*,
        # cavitatingBullet Allrun run potentialFoam before foamRun). Both keys
        # are read ONLY by potentialFoam — inert for foamRun — so they are
        # always emitted to keep potential-flow initialization available.
        try:
            is_fluid = region is None or region.isFluid()
        except (AttributeError, TypeError):
            is_fluid = True
        if is_fluid and 'Phi' not in solvers:
            # Read from the Phi linear-solver group, falling back to what this
            # block always emitted. The literal made motorBike (1e-7),
            # motorBikeSteady (1e-07) and simpleRushtonMRF (1e-8) unreachable.
            _phi = {'solver': 'GAMG', 'smoother': 'DIC',
                    'tolerance': 1e-6, 'relTol': 0.01}
            try:
                from foamflow.coredb.numerical_db import NumericalDB
                base = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
                        + '/linearSolvers/Phi')
                for leaf in ('solver', 'preconditioner', 'smoother',
                             'tolerance', 'relTol', 'maxIter'):
                    if db.exists(f'{base}/{leaf}'):
                        value = db.getValue(f'{base}/{leaf}')
                        if str(value).strip():
                            _phi[leaf] = value
            except Exception:
                logger.debug('Phi solver group unreadable; using the writer '
                             'defaults', exc_info=True)
            solvers['Phi'] = _phi
            # Read the authored value. The literal 5 meant the Hybrid
            # initialisation control was stored, shown, and then ignored — an
            # active numerical difference presented as a setting.
            _n_corr = 5
            try:
                from foamflow.coredb.region_db import RegionDB
                _rname = region.rname if region is not None else ''
                _xp = (RegionDB.getXPath(_rname)
                       + '/initialization/potentialFlow/nNonOrthogonalCorrectors')
                if db.exists(_xp):
                    _v = db.getValue(_xp)
                    if str(_v).strip():
                        _n_corr = int(float(_v))
            except (LookupError, ValueError, TypeError, AttributeError):
                logger.debug('potentialFlow corrector count unreadable; '
                             'using the writer default', exc_info=True)
            data['potentialFlow'] = {'nNonOrthogonalCorrectors': _n_corr}

        if field_bounds:
            data['fieldBounds'] = field_bounds

        return data
