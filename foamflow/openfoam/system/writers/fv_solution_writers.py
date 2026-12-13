import logging; from foamflow.openfoam.generation_report import writer_fault

from abc import abstractmethod
from foamflow.openfoam.system.writers.base import DictWriter

logger = logging.getLogger(__name__)


def _has_volume_fraction(db, rname=None) -> bool:
    """True when the case actually transports a volume fraction.

    Used to decide whether an interface-Courant bound means anything. Errs
    towards emitting the key when the model cannot be resolved, since dropping
    a control a case genuinely needs is worse than stating a redundant one.
    """
    try:
        from foamflow.coredb.models_db import ModelsDB; from foamflow.coredb.region_db import RegionDB  # noqa: E702
        return ModelsDB.anyMultiphaseRegion() if rname is None else RegionDB.isMultiphaseRegion(rname)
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
        pimple = {
            'nOuterCorrectors': db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/maxIterationsPerTimeStep'),
        }
        # SOL-002: the energy-corrector count behind the single-region
        # nEnergyCorrectors; pimpleMultiRegionControl.C:43 reads it from this
        # global dictionary (VoFcoolingCylinder2D asks for 2). Empty = unwritten.
        _n_energy = _solution_control_text(db, 'energyCorrectors')
        if _n_energy:
            pimple['nEnergyCorrectors'] = _n_energy
        # FA-A73-3: pimpleMultiRegionControl reads only nEnergyCorrectors here
        # (pimpleMultiRegionControl.C:37-43); the outerCorrector residual
        # controls are read per region (singleRegionCorrectorConvergenceControl.C:44).
        return {'PIMPLE': pimple}

    def finalize(self, is_transient, solvers, simple, pimple, relaxation_factors, field_bounds, db, region):
        from foamflow.openfoam.solver import findSolver
        solver_key = findSolver(getattr(region, 'rname', None))
        
        module = self._solver_module = solver_key.solver_module  # FA-RL7-1: no legacy name remap; O1 tail reads it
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
            if key in source_block or key in pimple:  # FA-RL7-5: steady reads them too
                algo_block[key] = source_block.get(key, pimple.get(key))

        # MULES interface spread/sweep passes. Set only when the case states
        # them (fv_solution reads them from the multiphase controls), so this
        # adds nothing to a project that left the fields empty.
        for key in ('nAlphaSpreadIter', 'nAlphaSweepIter', 'alphaSpreadDiff',
                    'flow', 'thermophysics', 'models'):
            if source_block.get(key) is not None:
                algo_block[key] = source_block[key]

        # The ddt default fvSchemes writes, a Scheme Overrides row included:
        # v13 switches LTS on from that alone (localEulerDdt.C:37-42), so the
        # LTS controls key on it rather than on the time combo (FF-0162).
        time_scheme = _effective_ddt_default(db)

        if time_scheme == 'localEuler':  # steady too: v13 keys LTS on the ddt word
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
                if key not in source_block or source_block[key] is None or source_block.get({'maxCo': '_algoMaxCo', 'maxDeltaT': '_algoMaxDeltaT'}.get(key, '')) is not None:  # FA-RG-10: the algorithm value wins
                    continue
                # maxAlphaCo bounds the local time step by the INTERFACE
                # Courant number, so it means nothing without a volume-fraction
                # field. angledDuctLTS is single-phase and its tutorial says
                # nothing about it; the writer emitted it anyway.
                if key == 'maxAlphaCo' and not _has_volume_fraction(db, getattr(region, 'rname', None)):
                    continue
                algo_block[key] = source_block[key]
            if 'maxCo' not in algo_block:
                try:
                    algo_block['maxCo'] = db.getValue('/runCalculation/runConditions/maxCourantNumber')
                except (LookupError, ValueError, TypeError, AttributeError):
                    algo_block['maxCo'] = '1'
            # SOL-004: LTS lower clip (setRDeltaT.C:68-70), read only under LTS.
            if source_block.get('_algoMinDeltaT') is not None:
                algo_block['minDeltaT'] = source_block['_algoMinDeltaT']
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

        # Residual control. NUM-D3 (user 15 Nov): a transient run writes the
        # criteria only when switched on; residualControl ends the run
        # (pimpleSingleRegionControl.C:106-124, convergenceControl.C:109-129).
        _criteria = (source_block.get('residualControl')
                     if not is_transient or transient_criteria_on(db) else None)
        if _criteria:
            res_ctrl = {}
            for k, v in _criteria.items():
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
            algo_key = 'SIMPLE' if simple_block_allowed(module, time_scheme) else 'PIMPLE'  # T8-S6 A6-1

        # SOL-001: end the outer loop early on per-field tolerances
        # (singleRegionCorrectorConvergenceControl.C:44,75-84). Only a block
        # with an outer-corrector loop reads it, i.e. PIMPLE.
        if algo_key == 'PIMPLE':
            # FA-RG2-11: the {tolerance; relTol} criteria flattened out of
            # residualControl above are the only relative criteria v13 reads,
            # in outerCorrectorResidualControl (C:75-84); authored text wins.
            # One outer corrector has no loop to end early: with FA-A73-2 keeping
            # residualControl for that case, the derived criteria are left out.
            try:
                _has_outer_loop = int(algo_block.get('nOuterCorrectors', 1) or 1) > 1
            except (TypeError, ValueError):
                _has_outer_loop = True
            _outer = {k: {'tolerance': v['tolerance'], 'relTol': v.get('relTol') or '0'}
                      for k, v in (_criteria or {}).items()
                      if _has_outer_loop and isinstance(v, dict) and str(v.get('tolerance') or '').strip()}
            _outer.update(read_outer_corrector_residual(db))
            if _outer:
                algo_block['outerCorrectorResidualControl'] = _outer

        # R2-fix5 SW (GG-195/323, LWB-064): each of relaxationFactors,
        # fieldBounds and potentialFlow can be switched off (default on).
        from foamflow.coredb.write_switches import isOn as _switchOn
        data = {
            'solvers': solvers,
            algo_key: algo_block,
        }
        if _switchOn(db, 'relaxationFactors'):
            data['relaxationFactors'] = relaxation_factors

        # potentialFoam support (fluid regions): the initializer needs a 'Phi'
        # solver entry + a 'potentialFlow' control dict (verticalChannel*,
        # cavitatingBullet Allrun run potentialFoam before foamRun). Both keys
        # are read ONLY by potentialFoam — inert for foamRun — so they are
        # always emitted to keep potential-flow initialization available.
        try:
            is_fluid = region is None or region.isFluid()
        except (AttributeError, TypeError):
            is_fluid = True
        # FA-A81-4: Hybrid initialisation runs potentialFoam, which needs both
        # entries (potentialFoam.C:87, 103-113), whatever the switch says.
        def _hybrid():
            try:
                from foamflow.coredb.region_db import RegionDB
                _rn = getattr(region, 'rname', region) or ''
                return str(db.getValue(RegionDB.getXPath(_rn)
                                       + '/initialization/potentialFlow/enabled')) == 'true'
            except Exception:  # noqa: BLE001 - no Hybrid element: not selected
                return False
        if is_fluid and 'Phi' not in solvers and (_switchOn(db, 'potentialFlow') or _hybrid()):
            # Read from the Phi linear-solver group, falling back to what this
            # block always emitted. The literal made motorBike (1e-7),
            # motorBikeSteady (1e-07) and simpleRushtonMRF (1e-8) unreachable.
            _phi = {'solver': 'GAMG', 'smoother': 'DIC',
                    'tolerance': 1e-6, 'relTol': 0.01}
            try:
                from foamflow.coredb.numerical_db import NumericalDB
                base = (NumericalDB.NUMERICAL_CONDITIONS_XPATH
                        + '/linearSolvers/Phi')
                # FA-RG3-3: every stored field of the group, through the reader
                # the other groups use (GAMG preconditioner written as the dict
                # with its smoother, the matrix-kind mapping, the GAMG keys).
                # A copy of six leaves lost the rest and wrote `GAMG` bare.
                from foamflow.openfoam.system.fv_solution import read_phi_solver_config
                _phi = read_phi_solver_config(db, base, _phi)
            except Exception as exc:
                writer_fault('fv_solution_writers.finalize', exc); logger.debug('Phi solver group unreadable; using the writer '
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
            data['potentialFlow'] = dict({'nNonOrthogonalCorrectors': _n_corr}, **_POTENTIAL_FLOW_REFS)  # FA-A78-15

        if False:  # FA-RG-7: no v13 source reads fieldBounds (bounds come from fvConstraints)
            data['fieldBounds'] = field_bounds

        return _with_yref(data, db)  # GG-171: alphaY needs PIMPLE.Yref


def _solution_control_text(db, leaf) -> str:
    """Text of numericalConditions/solutionControls/<leaf>, '' when absent."""
    try:
        from foamflow.coredb.numerical_db import NumericalDB
        value = db.getValue(
            NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/solutionControls/' + leaf)
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    return str(value or '').strip()


def parse_outer_corrector_residual(text) -> dict:
    """'(U|k|epsilon) 1e-4 0; p 1e-3' -> the outerCorrectorResidualControl dict.

    Entries are separated by ';', each is `<field or regex> <tolerance>
    [<relTol>]` (relTol defaults to 0, as angledDuct writes it). A regex is
    quoted in the output. An entry that does not parse voids the whole text, so
    a typo never writes half a control.
    """
    out = {}
    for entry in str(text or '').split(';'):
        words = entry.split()
        if not words:
            continue
        if len(words) not in (2, 3):
            return {}
        try:
            float(words[1])
            if len(words) == 3:
                float(words[2])
        except ValueError:
            return {}
        name = words[0].strip('"')
        if any(c in name for c in '()|*.[]^$+?'):
            name = '"' + name + '"'
        out[name] = {'relTol': words[2] if len(words) == 3 else '0',
                     'tolerance': words[1]}
    return out


def read_film_residual_control(db) -> dict:
    """'U 1e-5; alpha.* 1e-6' -> {'U': '1e-5', '"alpha.*"': '1e-6'} (GAP-V01-3).

    v13 reads each residualControl entry as ONE absolute value and refuses a
    dictionary (singleRegionConvergenceControl.C:41-60), so only `<field>
    <tolerance>` pairs are accepted; a malformed entry voids the whole text.
    """
    out = {}
    for entry in _solution_control_text(db, 'filmResidualControl').split(';'):
        words = entry.split()
        if not words:
            continue
        if len(words) != 2:
            return {}
        try:
            float(words[1])
        except ValueError:
            return {}
        name = words[0].strip('"')
        if any(c in name for c in '()|*.[]^$+?'):
            name = '"' + name + '"'
        out[name] = words[1]
    return out


def transient_criteria_on(db) -> bool:
    """NUM-D3: convergenceCriteria/useInTransient; a missing leaf reads off."""
    try:
        from foamflow.coredb.numerical_db import NumericalDB
        xpath = NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/useInTransient'
        return bool(db.exists(xpath)) and str(db.getValue(xpath)).strip().lower() == 'true'
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def read_outer_corrector_residual(db) -> dict:
    return parse_outer_corrector_residual(
        _solution_control_text(db, 'outerCorrectorResidualControl'))


def _effective_ddt_default(db) -> str:
    """The head word of the `ddtSchemes default` fvSchemes will write (FF-0162).

    FvSchemes._applySchemeOverrides applies the Scheme Overrides rows LAST and
    in order, so a `ddt / default` row wins over the Time Discretization combo
    and the last such row wins over earlier ones. v13 decides local time
    stepping from exactly this word (fv::localEulerDdt::enabled), so a
    `localEuler` set only through the dialog still needs maxDeltaT and the
    other LTS controls; without them v13 stops with "keyword maxDeltaT is
    undefined". Falls back to the time combo, and to '' when neither reads.
    """
    scheme = ''
    try:
        from foamflow.coredb.numerical_db import NumericalDB
        for row in NumericalDB.iterSchemeOverrides(db):
            if row['family'] == 'ddt' and row['key'] == 'default':
                words = str(row['scheme'] or '').split()
                if words:
                    scheme = words[0]
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('scheme overrides unreadable; using the time scheme',
                     exc_info=True)
    if scheme:
        return scheme
    try:
        return db.getValue('/numericalConditions/discretizationSchemes/time')
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


# --- GG-171 LTS Yref: used by V13FvSolutionWriter.finalize. ----------------

def parse_yref(text) -> dict:
    """'O2 0.1 CH4 0.1' (or 'O2=0.1, CH4=0.1') -> {'O2': '0.1', 'CH4': '0.1'};
    {} when the text is empty or does not pair up."""
    words = str(text or '').replace('=', ' ').replace(',', ' ').replace(';', ' ').split()
    if not words or len(words) % 2:
        return {}
    out = {}
    for name, value in zip(words[0::2], words[1::2]):
        try:
            float(value)
        except ValueError:
            return {}
        out[name] = value
    return out


def _with_yref(data, db):
    """multicomponentFluid reads `Yref` as a sub-dictionary whenever `alphaY`
    is present (setRDeltaT.C:90-96), so alphaY alone stops foamRun with
    "keyword Yref is undefined". Write the stored reference mass fractions;
    with none stored, drop alphaY and say so."""
    algo = data.get('PIMPLE') if isinstance(data, dict) else None
    if not isinstance(algo, dict) or 'alphaY' not in algo:
        return data
    try:
        yref = parse_yref(db.getValue('/runCalculation/runConditions/Yref'))
    except (LookupError, ValueError, TypeError, AttributeError):
        yref = {}
    if yref:
        algo['Yref'] = yref
        return data
    algo.pop('alphaY', None)
    try:
        from foamflow.openfoam.generation_report import GenerationReport
        GenerationReport.current().warn(
            'fvSolution PIMPLE: the LTS mass-fraction limiter (alphaY) was not written '
            'because no reference mass fractions (Yref) are set; OpenFOAM v13 needs both. '
            'Set them under Run Conditions > LTS Reference Mass Fractions.')
    except Exception:
        logger.debug('Yref report failed', exc_info=True)
    return data


# FA-A78-15: setRefCell stops when Phi (or p with -writep) needs a reference and
# potentialFlow names none (applications/solvers/potentialFoam/createFields.H:105-113,
# potentialFoam.C:150-158; src/finiteVolume/cfdTools/general/findRefCell/
# findRefCell.C:40-110). The keys are read only when a reference is needed.
_POTENTIAL_FLOW_REFS = {'PhiRefCell': 0, 'PhiRefValue': 0, 'pRefCell': 0, 'pRefValue': 0}


# RV-GEN-3 (GAP-V01-3): residualControl entries are single values
# (singleRegionConvergenceControl.C:41-60). A text that does not parse is
# refused at entry (numerical_conditions_page) and at generation
# (setup_api.rules); the writer no longer drops it without a word.
def film_residual_control_error(text) -> str:
    """'' when the text is empty or every entry is `<field or regex> <tolerance>`."""
    for entry in str(text or '').split(';'):
        words = entry.split()
        if not words:
            continue
        if len(words) != 2:
            return (f'"{entry.strip()}": each entry is <field or regex> <tolerance>, '
                    'entries separated by ";", e.g. U 1e-5; alpha.* 1e-6.')
        try:
            float(words[1])
        except ValueError:
            return f'"{entry.strip()}": the tolerance "{words[1]}" is not a number.'
    return ''


_read_film_residual_control_before_warning = read_film_residual_control


def read_film_residual_control(db) -> dict:
    text = _solution_control_text(db, 'filmResidualControl')
    error = film_residual_control_error(text)
    if error:
        logger.warning('filmResidualControl not written: %s', error)
        return {}
    return _read_film_residual_control_before_warning(db)


# T8-S6 (A5-3, A6-1): ONE rule for the ddt default. fvSchemes decided the word in two
# generators (FvSchemes._constructDdtSchemes, _generateShockFluid) and fvSolution and the BC
# gates read a third copy that knew only the Scheme Overrides rows and the time combo. So a
# steady multiphaseEuler case was written `ddt default localEuler` while fvSolution saw
# 'firstOrderImplicit' and left maxDeltaT out (v13 multiphaseEuler/setRDeltaT.C:60-62 "keyword
# maxDeltaT is undefined"), and a steady incompressibleFluid case with a stored localEuler got
# a SIMPLE block although v13 falls back to SIMPLE only for steady schemes
# (singleRegionSolutionControl.C:57-62 "keyword PIMPLE is undefined"). Every reader now asks
# base_ddt_default (what the generators write before the override rows) or
# _effective_ddt_default (the word v13 reads, override rows included).
from foamflow.coredb.numerical_db import NumericalDB as _NumericalDB; _TIME_CHOICE_DDT = _NumericalDB.TIME_CHOICE_TO_DDT_SCHEME  # REG_834b u: the one table, not a copy


def base_ddt_default(db) -> str:
    """The head word of `ddtSchemes default` the fvSchemes generators write for a fluid region,
    before the Scheme Overrides rows ('' when the transient time combo reads nothing known).

    * the time combo `localEuler`: local time stepping, steady or transient (pitzDailyLTS,
      counterFlowFlame2DLTS);
    * transient: the combo's scheme (Euler / backward); the density-based shockFluid reads it too
      (v13 shockFluid builds fvm::ddt through the ddtScheme table, correctDensity.C:38,
      momentumPredictor.C:52) and falls back to Euler;
    * steady: localEuler for the modules FoamFlow runs steady by local time stepping
      (allRoundSolver, and the density-based shockFluid), else steadyState.
    """
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.openfoam.solver import allRoundSolver, is_density_based
    try:
        time = db.getValue('/numericalConditions/discretizationSchemes/time') or ''
    except (LookupError, ValueError, TypeError, AttributeError):
        time = ''
    if time == 'localEuler':
        return 'localEuler'
    flag = db.getValue(GeneralDB.GENERAL_XPATH + '/timeTransient')
    if flag not in ('true', 'false'):     # a reader without the leaf: the case flag
        flag = 'true' if GeneralDB.isTimeTransient() else 'false'
    if flag == 'true':
        return _TIME_CHOICE_DDT.get(time, 'Euler' if is_density_based() else '')
    if is_density_based() or allRoundSolver():
        return 'localEuler'
    return 'steadyState'


def _override_ddt_default(db) -> str:
    """The head word of the last Scheme Overrides `ddt / default` row ('' when none)."""
    scheme = ''
    try:
        from foamflow.coredb.numerical_db import NumericalDB
        for row in NumericalDB.iterSchemeOverrides(db):
            if row['family'] == 'ddt' and row['key'] == 'default':
                words = str(row['scheme'] or '').split()
                if words:
                    scheme = words[0]
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('scheme overrides unreadable; using the time scheme', exc_info=True)
    return scheme


def _effective_ddt_default(db) -> str:  # noqa: F811 -- T8-S6 end-of-file override
    """The head word of the `ddtSchemes default` fvSchemes writes and v13 reads (FF-0162): the
    last Scheme Overrides `ddt / default` row, else base_ddt_default."""
    scheme = _override_ddt_default(db)
    if scheme:
        return scheme
    try:
        return base_ddt_default(db)
    except (AssertionError, LookupError, ValueError, TypeError, AttributeError):
        logger.debug('ddt rule unreadable; using the time combo', exc_info=True)
    try:
        return db.getValue('/numericalConditions/discretizationSchemes/time')
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


def simple_block_allowed(module: str, ddt_default: str) -> bool:
    """v13 singleRegionSolutionControl.C:57-62: the solution dictionary falls back to SIMPLE
    only when the schemes are steady, i.e. `ddt default steadyState`; incompressibleFluid is
    the one module FoamFlow writes a SIMPLE block for. Local time stepping (localEuler) is a
    pseudo-transient steady run, so it gets PIMPLE with its LTS controls; any other transient
    ddt default on a steady case is refused before generation (NumericalDB.steadyDdtConflict)."""
    return module == 'incompressibleFluid' and ddt_default != 'localEuler'


# ----------------------------------------------------------------------------- Step O1 (24-11)
# Steady VoF runs as local time stepping (ddt localEuler; incompressibleVoF.H:41-42, compressibleVoF.H:41-42,
# incompressibleMultiphaseVoF.H:39-40 "pseudo-transient and steady simulations"). A steady case takes SIMPLE as
# its source block, so the VoF LTS controls fv_solution holds in PIMPLE never reached the file. v13 reads them
# from the PIMPLE dictionary, each with the default below (lookupOrDefault; no bound is enforced):
#   VoFSolver/setRDeltaT.C:39-85 maxCo 0.9; maxDeltaT (required while U is 0, always written above);
#     minDeltaT and rDeltaTDampingCoeff optional, no default (written only when set).
#   twoPhaseVoFSolver/setInterfaceRDeltaT.C:42-77 maxCo 0.9, maxAlphaCo 0.2, rDeltaTSmoothingCoeff 0.1,
#     nAlphaSpreadIter 1, alphaSpreadDiff 0.2, alphaSpreadMax 0.99, alphaSpreadMin 0.01, nAlphaSweepIter 5.
#   multiphaseVoFSolver/setInterfaceRDeltaT.C:42-62 maxCo 0.9, maxAlphaCo 0.2, rDeltaTSmoothingCoeff 0.1,
#     alphaSpreadMax 0.99, alphaSpreadMin 0.01.
# maxCo and maxAlphaCo come from the Run Conditions Courant rows (always stored), the algorithm Max Courant
# number winning (FA-RG-10); the other keys take the value the case set, else the v13 default.
STEADY_VOF_LTS_DEFAULTS = {
    'two_phase': (('rDeltaTSmoothingCoeff', '0.1'), ('nAlphaSpreadIter', '1'), ('alphaSpreadDiff', '0.2'),
                  ('alphaSpreadMax', '0.99'), ('alphaSpreadMin', '0.01'), ('nAlphaSweepIter', '5')),
    'multiphase': (('rDeltaTSmoothingCoeff', '0.1'), ('alphaSpreadMax', '0.99'), ('alphaSpreadMin', '0.01')),
}
STEADY_VOF_LTS_FAMILY = {'incompressibleVoF': 'two_phase', 'compressibleVoF': 'two_phase',
                         'incompressibleMultiphaseVoF': 'multiphase', 'compressibleMultiphaseVoF': 'multiphase'}


def steady_vof_lts_family(db, module: str, is_transient: bool):
    """'two_phase' / 'multiphase' when the case is a steady VoF run by local time stepping, else None."""
    if is_transient or _effective_ddt_default(db) != 'localEuler':
        return None
    return STEADY_VOF_LTS_FAMILY.get(module)


_finalize_before_o1 = V13FvSolutionWriter.finalize


def _finalize_o1(self, is_transient, solvers, simple, pimple, relaxation_factors, field_bounds, db, region):
    out = _finalize_before_o1(self, is_transient, solvers, simple, pimple, relaxation_factors, field_bounds,
                              db, region)
    # The module finalize above decided (one D2 decision, guard C2), not a second findSolver call.
    module = getattr(self, '_solver_module', None)
    family = steady_vof_lts_family(db, module, is_transient)
    block = out.get('PIMPLE') if isinstance(out, dict) else None
    if family is None or block is None:
        return out
    if simple.get('_algoMaxCo') is None and pimple.get('maxCo') is not None:
        block['maxCo'] = pimple['maxCo']
    if pimple.get('maxAlphaCo') is not None:
        block['maxAlphaCo'] = pimple['maxAlphaCo']
    if pimple.get('rDeltaTDampingCoeff') is not None:
        block['rDeltaTDampingCoeff'] = pimple['rDeltaTDampingCoeff']
    for key, default in STEADY_VOF_LTS_DEFAULTS[family]:
        value = pimple.get(key)
        block[key] = value if value is not None and str(value).strip() else default
    return out


V13FvSolutionWriter.finalize = _finalize_o1
