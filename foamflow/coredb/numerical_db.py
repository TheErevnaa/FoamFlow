#!/usr/bin/env python
# -*- coding: utf-8 -*-

import math
from enum import Enum


class PressureVelocityCouplingScheme(Enum):
    SIMPLE = 'SIMPLE'
    SIMPLEC = 'SIMPLEC'


class ImplicitDiscretizationScheme(Enum):
    FIRST_ORDER_IMPLICIT = 'firstOrderImplicit'
    SECOND_ORDER_IMPLICIT = 'secondOrderImplicit'
    # Local Time Stepping (localEuler ddt): pseudo-transient march to steady
    # state with per-cell local time steps (e.g. counterFlowFlame2DLTS).
    LOCAL_EULER = 'localEuler'


class UpwindDiscretizationScheme(Enum):
    FIRST_ORDER_UPWIND = 'firstOrderUpwind'
    SECOND_ORDER_UPWIND = 'secondOrderUpwind'
    # TVD limited-linear scheme (Gauss limitedLinear <psi>), required for e.g.
    # supersonic compressible flow and buoyancy-driven natural convection
    # (cf. tutorials fluid/forwardStep, fluid/buoyantCavity). 2026-06-12
    LIMITED_LINEAR = 'limitedLinear'
    VAN_LEER = 'vanLeer'
    VAN_LEER_VECTOR = 'vanLeerV'
    # R2-fix2 H (widget + XSD; the fvSchemes mapping is M's): GG-003/GG-454
    # limitedLinearV, GG-029 LUST, GG-102 vanAlbada/vanAlbadaV, GG-653..656
    # species limitedLinear01 (v13 limitedLinear.H, LUST.H, vanAlbada.H).
    LIMITED_LINEAR_V = 'limitedLinearV'
    LUST = 'LUST'
    VAN_ALBADA = 'vanAlbada'
    VAN_ALBADA_V = 'vanAlbadaV'
    LIMITED_LINEAR_01 = 'limitedLinear01'
    # GG-030: the tutorial form `Gauss linearUpwind grad(U)`; Second Order
    # Upwind keeps writing linearUpwind momentumReconGrad.
    SECOND_ORDER_UPWIND_GRAD_U = 'secondOrderUpwindGradU'


class InterpolationScheme(Enum):
    LINEAR = 'linear'
    MOMENTUM_WEIGHTED_RECONSTRUC = 'momentumWeightedReconstruct'
    MOMENTUM_WEIGHTED = 'momentumWeighted'


# Formulation and FluxType stubs removed

# FA-A23-5: the shockFluid page default for momentum / energy / turbulence is the OpenFOAM 13
# tutorial scheme (tutorials/shockFluid/forwardStep/system/fvSchemes:43-45: reconstruct(rho|T)
# vanLeer, reconstruct(U) vanLeerV).  leaf: (default of the other modules, shockFluid default).
SHOCK_FLUID_SCHEME_DEFAULTS = {
    'momentum': ('secondOrderUpwind', 'vanLeerV'),
    'energy': ('secondOrderUpwind', 'vanLeer'),
    'turbulentKineticEnergy': ('firstOrderUpwind', 'vanLeer'),
}


def applyShockFluidSchemeDefaults(db, toShockFluid: bool):
    """On a switch to (from) shockFluid, a leaf that still holds the other modules' default
    takes the shockFluid default (and back); a value the user chose is kept."""
    for leaf, (generic, shock) in SHOCK_FLUID_SCHEME_DEFAULTS.items():
        xpath = f'/numericalConditions/discretizationSchemes/{leaf}'
        old, new = (generic, shock) if toShockFluid else (shock, generic)
        if db.getValue(xpath) == old:
            db.setValue(xpath, new)


class NumericalDB:
    _BREAK = chr(10) + chr(10)

    NUMERICAL_CONDITIONS_XPATH = '/numericalConditions'
    CONVERGENCE_CRITERIA_XPATH = NUMERICAL_CONDITIONS_XPATH + '/convergenceCriteria'
    SCHEME_OVERRIDES_XPATH = NUMERICAL_CONDITIONS_XPATH + '/schemeOverrides'
    RELAXATION_OVERRIDES_XPATH = NUMERICAL_CONDITIONS_XPATH + '/relaxationOverrides'

    @staticmethod
    def _child_text(element, name: str, default: str = '') -> str:
        child = element.find(f'{{https://foamflow.org}}{name}')
        if child is None:
            child = element.find(name)
        if child is None or child.text is None:
            return default
        return child.text

    @staticmethod
    def iterSchemeOverrides(db) -> list[dict]:
        if not db.exists(NumericalDB.SCHEME_OVERRIDES_XPATH):
            return []

        overrides = []
        for element in db.getElements(NumericalDB.SCHEME_OVERRIDES_XPATH + '/override'):
            overrides.append({
                'family': element.get('family', ''),
                'key': element.get('key', ''),
                'scheme': NumericalDB._child_text(element, 'scheme'),
            })
        return overrides

    # ---------------------------------------------------------- FF-0103 --
    # The v13 modules whose phase-fraction solve IS twoPhaseSolver::alphaSolve,
    # found by following `public twoPhaseSolver` through twoPhaseVoFSolver in
    # the v13 tree. The MULTIPHASE VoF modules run a different alphaPredictor
    # that carries neither fatal, so a refusal that fired on them would be
    # refusing something v13 accepts.
    TWO_PHASE_ALPHA_MODULES = ('incompressibleVoF', 'compressibleVoF',
                               'incompressibleDriftFlux')

    # What alphaSolve accepts for `ddt(alpha)`. It asks with isType<>, not by
    # name, so these are exact scheme names rather than prefixes -- except that
    # a scheme may carry coefficients after it (`CrankNicolson 0.9`), which is
    # why only the first token is ever compared.
    ALPHA_DDT_ANY_SUB_CYCLES = ('Euler', 'localEuler')
    ALPHA_DDT_ONE_SUB_CYCLE_ONLY = ('CrankNicolson',)

    # The ddt scheme the schemes writer emits as the section DEFAULT for each
    # transient time choice. This is a SECOND copy of the mapping in
    # FvSchemes._constructDdtSchemes and it is deliberate: a refusal has to
    # know what the user's choice MEANS before any writer has run. The FF-0103
    # tripwire holds the two copies equal.
    TIME_CHOICE_TO_DDT_SCHEME = {
        'firstOrderImplicit': 'Euler',
        'secondOrderImplicit': 'backward',
        'localEuler': 'localEuler',
    }

    @staticmethod
    def _solverModule(rname=None) -> str:
        """The v13 module this case will run, or '' when it cannot be named.

        A case whose solver does not resolve cannot be told what that solver
        refuses, and guessing would block authoring that is perfectly legal.
        """
        try:
            from foamflow.openfoam.solver import findSolver
            return getattr(findSolver(rname), 'solver_module', '') or ''  # MRMP: the region's module
        except Exception:
            return ''

    @staticmethod
    def _isTwoPhaseAlphaCase(module=None, rname=None) -> bool:
        """Whether twoPhaseSolver::alphaSolve is the code that will read these
        values. `module` is accepted so a caller that already knows can say so
        rather than paying for the lookup twice."""
        if module is None:
            module = NumericalDB._solverModule(rname)
        return module in NumericalDB.TWO_PHASE_ALPHA_MODULES

    @staticmethod
    def effectiveAlphaDdtScheme(db, time=None, overrides=None) -> str:
        """The scheme v13 will find for `ddt(alpha)`, or '' when the question
        has no honest answer for this case.

        Resolution order is OpenFOAM's own: an entry naming `ddt(alpha)` wins,
        then the section `default`, and with neither of those it is whatever
        the schemes writer will emit as that default from the time choice.

        `time` and `overrides` are the values a caller is PROPOSING. A dialog
        that has not written its rows yet, or a page about to save a new time
        choice, must be answered about what it is asking for and not about what
        is already stored.
        """
        if overrides is None:
            overrides = [(o['family'], o['key'], o['scheme'])
                         for o in NumericalDB.iterSchemeOverrides(db)]
        ddt = {key: scheme for family, key, scheme in overrides
               if family == 'ddt'}
        scheme = ddt.get('ddt(alpha)') or ddt.get('default')
        if scheme:
            return scheme

        if time is None:
            time = db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH
                               + '/discretizationSchemes/time')
        if time == 'localEuler':
            # Short-circuits ahead of the transient test in the writer too.
            return 'localEuler'

        from foamflow.coredb.general_db import GeneralDB
        if not GeneralDB.isTimeTransient():
            # A steady case emits `steadyState` whatever the time combo says,
            # and twoPhaseSolver is a transient module: the alpha solve below
            # is not the code that will read these values.
            return ''
        return NumericalDB.TIME_CHOICE_TO_DDT_SCHEME.get(time or '', '')

    @staticmethod
    def alphaDdtConflict(db, time=None, subCycles=None, overrides=None,
                         module=None, rname=None) -> str:
        """The reason OpenFOAM v13 will abort this case at its first time step
        over the phase-fraction solve, or '' when it will not.

        Mirrors `twoPhaseSolver::alphaSolve`
        (applications/modules/twoPhaseSolver/alphaPredictor.C), which resolves
        `ddt(alpha)` and then:

            Euler / localEuler                  -> runs
            CrankNicolson, nAlphaSubCycles > 1  -> FatalError, "Sub-cycling is
                                                   not supported with the
                                                   CrankNicolson ddt scheme"
            anything else                       -> FatalError, "Only Euler and
                                                   CrankNicolson ddt schemes
                                                   are supported"

        Both fatals are the same lookup in the same function twenty lines
        apart, so one predicate answers both. The sentence returned names BOTH
        controls, because either one of them may be the one the user meant to
        change.

        The questions are asked cheapest-first, and the SOLVER is asked last.
        Every save on this page reaches here; resolving the solver walks the
        capability registry, and the answer only ever matters once everything
        cheaper has already said there may be a conflict.
        """
        scheme = NumericalDB.effectiveAlphaDdtScheme(db, time, overrides)
        head = scheme.split()[0] if scheme else ''
        if not head or head in NumericalDB.ALPHA_DDT_ANY_SUB_CYCLES:
            return ''

        if head in NumericalDB.ALPHA_DDT_ONE_SUB_CYCLE_ONLY:
            if subCycles is None:
                subCycles = db.getValue(
                    NumericalDB.multiphaseNumericsXPath(rname)  # MRMP: per region
                    + '/maxIterationsPerTimeStep')
            # A3-09: `constant 4` is evaluated like `4`. A count that cannot
            # be decided here is not a conflict; alphaDdtSubCycleWarning
            # tells the user instead.
            count = NumericalDB.subCycleCount(subCycles)
            if count is None or count <= 1:
                return ''
            if not NumericalDB._isTwoPhaseAlphaCase(module, rname):
                return ''
            return (
                'OpenFOAM v13 stops a two-phase VoF run at its first time '
                'step when the phase-fraction solve is sub-cycled under a '
                'CrankNicolson ddt scheme (twoPhaseSolver::alphaSolve).'
                + NumericalDB._BREAK +
                'This case asks for %d sub-cycles with ddt(alpha) = %s.'
                % (count, scheme)
                + NumericalDB._BREAK +
                'Set Sub-Cycles per Time Step to 1, or choose another ddt '
                'scheme in Advanced Scheme Overrides.')

        if not NumericalDB._isTwoPhaseAlphaCase(module, rname):
            return ''
        return (
            'OpenFOAM v13 accepts only Euler, localEuler and CrankNicolson '
            'for ddt(alpha) on a two-phase VoF run, and stops at the first '
            'time step otherwise (twoPhaseSolver::alphaSolve).'
            + NumericalDB._BREAK +
            'This case resolves ddt(alpha) to %s.' % scheme
            + NumericalDB._BREAK +
            'Change the Time Discretization Scheme, or set ddt(alpha) in '
            'Advanced Scheme Overrides to Euler or CrankNicolson.')

    @staticmethod
    def subCycleCount(text):
        """A3-09. The sub-cycle count `text` states, or None when it cannot be
        decided before the run: a whole number, or a `constant` Function1 of
        one (`constant 4`). Any other Function1 is evaluated by v13 at run
        time."""
        words = str(text if text is not None else '').split()
        if len(words) == 2 and words[0] == 'constant':
            words = words[1:]
        if len(words) != 1:
            return None
        try:
            value = float(words[0])
        except ValueError:
            return None
        if not math.isfinite(value) or value != int(value):
            return None
        return int(value)

    @staticmethod
    def alphaDdtSubCycleWarning(db, time=None, subCycles=None, overrides=None,
                                module=None, rname=None) -> str:
        """A3-09. A warning when ddt(alpha) is CrankNicolson on a two-phase
        VoF run and the sub-cycle count is a Function1 that cannot be
        evaluated here: v13 stops the run if it evaluates to more than one.
        '' otherwise. alphaDdtConflict answers every count that CAN be decided.
        """
        scheme = NumericalDB.effectiveAlphaDdtScheme(db, time, overrides)
        head = scheme.split()[0] if scheme else ''
        if head not in NumericalDB.ALPHA_DDT_ONE_SUB_CYCLE_ONLY:
            return ''
        if subCycles is None:
            subCycles = db.getValue(NumericalDB.multiphaseNumericsXPath(rname)  # MRMP: per region
                                    + '/maxIterationsPerTimeStep')
        if NumericalDB.subCycleCount(subCycles) is not None:
            return ''
        if not NumericalDB._isTwoPhaseAlphaCase(module, rname):
            return ''
        return (
            'Sub-Cycles per Time Step is "%s", which OpenFOAM evaluates during '
            'the run. With ddt(alpha) = %s, OpenFOAM v13 stops the run if it '
            'is more than 1 (twoPhaseSolver::alphaSolve).' % (str(subCycles).strip(), scheme)
            + NumericalDB._BREAK +
            'Use 1, or choose another ddt scheme in Advanced Scheme Overrides.')

    # The module whose steady outer-loop block the fvSolution writer emits as
    # SIMPLE, with no PIMPLE beside it (fv_solution_writers.py, algo_key).
    SIMPLE_ONLY_STEADY_MODULES = ('incompressibleFluid',)

    @staticmethod
    def steadyDdtConflict(db, overrides=None, module=None) -> str:
        """The reason v13 will stop this case before its first iteration
        because a transient ddt default meets a SIMPLE-only fvSolution, or ''.

        v13 picks the outer-loop dictionary in singleRegionSolutionControl.C:
        SIMPLE only when PIMPLE is absent AND `ddtSchemes default` is
        steadyState; anything else makes it read PIMPLE, which a steady
        incompressibleFluid case does not have ("keyword PIMPLE is
        undefined"). Only the section DEFAULT decides it, so a per-field
        entry under a steadyState default is not refused.

        `overrides` are the rows a caller is PROPOSING, as for
        alphaDdtConflict.
        """
        if overrides is None:
            overrides = [(o['family'], o['key'], o['scheme'])
                         for o in NumericalDB.iterSchemeOverrides(db)]
        scheme = {key: scheme for family, key, scheme in overrides
                  if family == 'ddt'}.get('default', '')
        head = scheme.split()[0] if scheme.split() else ''
        if not head or head == 'steadyState':
            return ''

        from foamflow.coredb.general_db import GeneralDB
        if GeneralDB.isTimeTransient():
            return ''
        if module is None:
            module = NumericalDB._solverModule()
        if module not in NumericalDB.SIMPLE_ONLY_STEADY_MODULES:
            return ''
        return (
            'OpenFOAM v13 runs a steady incompressible case with the SIMPLE '
            'algorithm only when the ddt default is steadyState; any other '
            'ddt default makes it look for a PIMPLE dictionary this case '
            'does not have, and it stops before the first iteration.'
            + NumericalDB._BREAK +
            'Advanced Scheme Overrides sets ddt default to %s.' % scheme
            + NumericalDB._BREAK +
            'Set ddt default to steadyState, or make the case transient on '
            'the General page.')

    @staticmethod
    def iterRelaxationOverrides(db) -> list[dict]:
        if not db.exists(NumericalDB.RELAXATION_OVERRIDES_XPATH):
            return []

        overrides = []
        for element in db.getElements(NumericalDB.RELAXATION_OVERRIDES_XPATH + '/override'):
            overrides.append({
                'field': element.get('field', ''),
                'factor': NumericalDB._child_text(element, 'factor'),
                'finalFactor': NumericalDB._child_text(element, 'finalFactor'),
                'target': NumericalDB._child_text(element, 'target', 'auto') or 'auto',
            })
        return overrides


# ---- MRMP / FF-0841: the multiphase numerics are per region --------------------------------------------
# v13 reads the alpha/MULES controls and the region PIMPLE from system/<region>/fvSolution (every multi-
# region tutorial has its own system/<region>/fvSolution), so the block moved from
# /numericalConditions/multiphase to regions/region/multiphase/numerics. The alpha checks above judge one
# region; called without a region they judge every multiphase region of the case (the sole region of a
# single-region case) and give the first reason. Appended so no register-cited line moves.

def _multiphaseNumericsXPath(rname):
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.multiphaseNumericsXPath(rname)


def _multiphase(rname, leaf, db=None):
    """A leaf of the region's multiphase numerics block, or None when the store does not hold it."""
    from foamflow.coredb import coredb
    db = db if db is not None else coredb.CoreDB()
    xpath = _multiphaseNumericsXPath(rname) + '/' + leaf
    return db.getValue(xpath) if db.exists(xpath) else None


def _numericsRegions(db) -> list:
    """The regions a case-level alpha check judges: the sole region, or every multiphase region."""
    from foamflow.coredb.region_db import RegionDB
    regions = db.getRegions()
    return list(regions) if len(regions) <= 1 else RegionDB.multiphaseRegions(db)


def _perRegion(check):
    def judged(db, time=None, subCycles=None, overrides=None, module=None, rname=None):
        if rname is not None:
            return check(db, time, subCycles, overrides, module, rname)
        for r in _numericsRegions(db):
            reason = check(db, time, subCycles, overrides, module, r)
            if reason:
                return reason
        return ''
    judged.__wrapped__ = check
    judged.__doc__ = check.__doc__
    return staticmethod(judged)


NumericalDB.multiphaseNumericsXPath = staticmethod(_multiphaseNumericsXPath)
NumericalDB.multiphase = staticmethod(_multiphase)
NumericalDB.alphaDdtConflict = _perRegion(NumericalDB.alphaDdtConflict)
NumericalDB.alphaDdtSubCycleWarning = _perRegion(NumericalDB.alphaDdtSubCycleWarning)


# FF-1117b (R11.15 t1, D-MP; appended so no cited line moves, FF-H712). "Use Momentum Predictor" is
# stored only when the user states it; absent, it is the v13 default of the region's solver module.
# Every module reads it through fluidSolutionControl, default true
# (src/finiteVolume/cfdTools/general/solutionControl/solutionControl/fluidSolutionControl/
# fluidSolutionControl.C:51), except multiphaseEuler, which reads it from the PIMPLE dict with default
# false (applications/modules/multiphaseEuler/multiphaseEuler.C:53, :107). The template stored a
# literal `true` for every case, so every multiphaseEuler case ran with the predictor on although no
# v13 multiphaseEuler tutorial asks for it (26 leave it unset, wallBoilingIATE says no): bubbleColumn
# and fluidisedBed diverged (test_24, test_25, test_192).
USE_MOMENTUM_PREDICTOR_XPATH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/useMomentumPredictor'


def momentumPredictorDefault(rname=None) -> bool:
    """The v13 default of momentumPredictor for the solver module of region *rname*."""
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver(rname)
    except Exception:  # noqa: BLE001 - no solver resolves yet (new project): the fluidSolutionControl default
        return True
    if cmd is not None and (getattr(cmd, 'solver_module', None) == 'multiphaseEuler'
                            or getattr(cmd, 'physics_family', None) == 'euler_euler'):
        return False
    return True


def useMomentumPredictor(db=None, rname=None) -> bool:
    """The stated Use Momentum Predictor, else the module's v13 default."""
    from foamflow.coredb import coredb
    db = db if db is not None else coredb.CoreDB()
    if db.exists(USE_MOMENTUM_PREDICTOR_XPATH):
        return db.getValue(USE_MOMENTUM_PREDICTOR_XPATH) == 'true'
    return momentumPredictorDefault(rname)


NumericalDB.momentumPredictorDefault = staticmethod(momentumPredictorDefault)
NumericalDB.useMomentumPredictor = staticmethod(useMomentumPredictor)

# FF-1119a (R11.17 v1, owner YES 2026-12-16 "relaxation option A"; appended so no cited line moves, FF-H712).
# v13 relaxes a field or an equation only when fvSolution names it: solution.C:142-143 start the field and equation
# defaults at 0, relaxField()/relaxEquation() (solution.C:247-268) are true only for a named entry or a `default`
# one, and fvMatrix::relax() is skipped otherwise, i.e. factor 1, no relaxation. The template's 0.3/0.7/0.9 are
# steady (SIMPLE) stabilisers; a transient (PIMPLE) case wrote them as well (fluidisedBed stops at step 62 with
# them, runs to t 0.3 with the tutorial's `".*" 1`). A transient case therefore keeps its own factors in
# numericalConditions/transientRelaxationFactors (optional, every leaf optional): a leaf is a factor the user set
# and is written; an absent leaf is not set and writes nothing. The steady block is left as it is, so switching
# the time mode never carries the steady defaults into a transient case or the reverse.
TRANSIENT_RELAXATION_XPATH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/transientRelaxationFactors'
STEADY_RELAXATION_XPATH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/underRelaxationFactors'
NOT_SET_TEXT = 'not set (v13: no relaxation)'


def transientRelaxationFactor(db, leaf) -> str:
    """The factor a transient case states for *leaf* (``pressure``, ``momentumFinal``...), '' when not set."""
    xpath = f'{TRANSIENT_RELAXATION_XPATH}/{leaf}'
    try:
        return (db.getValue(xpath) or '').strip() if db.exists(xpath) else ''
    except (LookupError, ValueError, TypeError):
        return ''


def relaxationFactor(db, leaf, transient=None):
    """The page factor *leaf* the writer uses: the steady block's value for a steady case, the stated transient
    factor for a transient one, None when a transient case does not set it (nothing is written)."""
    if transient is None:
        from foamflow.coredb.general_db import GeneralDB
        transient = GeneralDB.isTimeTransient()
    if transient:
        return transientRelaxationFactor(db, leaf) or None
    return db.getValue(f'{STEADY_RELAXATION_XPATH}/{leaf}')


NumericalDB.TRANSIENT_RELAXATION_XPATH = TRANSIENT_RELAXATION_XPATH
NumericalDB.transientRelaxationFactor = staticmethod(transientRelaxationFactor)
NumericalDB.relaxationFactor = staticmethod(relaxationFactor)


def setTransientRelaxationFactors(values) -> None:
    """State transient factors: *values* maps a leaf (``momentum``, ``pressureFinal``...) to its text; '' removes
    the leaf (not set). Creates the optional block on demand. For plans, scripts and tests; the page and the API
    go through numerics.page (conditions_rules)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.unchanged_value_writer import UnchangedValueSkippingWriter
    db = coredb.CoreDB()
    writer = UnchangedValueSkippingWriter()
    for leaf, text in values.items():
        xpath = f'{TRANSIENT_RELAXATION_XPATH}/{leaf}'
        text = '' if text is None else str(text).strip()
        if text:
            writer.appendOptional(xpath, text, leaf)
        elif db.exists(xpath):
            writer.removeElement(xpath)
    if writer.write() != 0:
        raise ValueError(writer.firstError().toMessage())


NumericalDB.setTransientRelaxationFactors = staticmethod(setTransientRelaxationFactors)
