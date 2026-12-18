# -*- coding: utf-8 -*-
"""Rules of the Numerical Conditions page (S4-1), as plain functions.

``solution/numerical_conditions/numerical_conditions_page.py`` and the
``numerics.page.*`` operations share them, so the page and a command make
the same store changes and say the same things.

The page's state is a flat dict of **values** keyed by the controls' object
names: texts as typed for line edits, the item's data (a string) for
choices, booleans for tick boxes, radios and checkable groups. Beside it a
**context** holds what the page remembers between its load and its save:

* ``optional_schemes_stored``: the optional scheme leaves (gradientLimiter,
  pressureFlux, fluxScheme) the store held at load;
* ``phase_pressure_offered`` / ``euler``: multiphaseEuler (implicitPhasePressure
  and alphaClip are offered only there);
* ``alpha_offered`` / ``alpha_edited``: the strict phase-fraction set
  (NUM-D4) governs the case / the counts typed since the load (NUM-D4b);
* ``mules_auto_offered`` / ``mules_edited`` / ``mules_stored``: the
  stationary-phase MULES rule (DFX-A9) / a variant picked since the load /
  the stored variant.

:func:`read` and :func:`context` give what the page shows after a load;
:func:`offered` which controls a person can change; :func:`apply_edits` a
person's edits with the page's side effects (typing a count unticks its
Automatic box); :func:`reset` Reset to Defaults; :func:`save_plan` the
page's save: its checks (in its order, with its texts) and the writer items,
which :func:`queue` puts on an ``UnchangedValueSkippingWriter``.
"""
from __future__ import annotations

import math
from xml.sax.saxutils import escape

NC = '/numericalConditions'
NS = 'xmlns="https://foamflow.org"'

# ----------------------------------------------------------------------------- controls
SOLUTION_CONTROLS = ('correctPhi', 'moveMeshOuterCorrectors', 'correctMeshPhi', 'transportCorrectionFinal',
                     'faceMomentum', 'dragCorrection', 'VmDdtCorrection', 'transportPredictionFirst',
                     'simpleRho', 'flow', 'thermophysics', 'models')
TRISTATE = ('default', 'yes', 'no')
REFERENCE_AXES = (('x', 'referencePressureLocationX'), ('y', 'referencePressureLocationY'),
                  ('z', 'referencePressureLocationZ'))
DENSITY_LIMITS = ('densityMin', 'densityMax')
ALPHA_ITERATIONS = ('numberOfAlphaSpreadIterations', 'numberOfAlphaSweepIterations')
NUMERIC_CONTROLS = ('alphaSpreadMin', 'alphaSpreadMax', 'algorithmMaxCo', 'algorithmMaxDeltaT', 'energyCorrectors',
                    'outerCorrectorResidualControl', 'filmResidualControl', 'algorithmMinDeltaT',
                    'alphaSpreadDiff', 'pressureReferenceCell', 'maxParticleVolumeFraction')
# (control, leaf, writer label)
SCHEMES = (('discretizationSchemeMomentum', 'momentum', 'Momentum Discretization Scheme'),
           ('discretizationSchemeEnergy', 'energy', 'Energy Discretization Scheme'),
           ('discretizationSchemeTurbulence', 'turbulentKineticEnergy', 'Turbulence Discretization Scheme'),
           ('discretizationSchemeVolumeFraction', 'volumeFraction', 'Volume Fraction Discretization Scheme'),
           ('discretizationSchemeScalar', 'scalar', 'Scalar Discretization Scheme'),
           ('discretizationSchemeSpecies', 'species', 'Species Discretization Scheme'))
_UPWIND = ('firstOrderUpwind', 'secondOrderUpwind')
_TVD = _UPWIND + ('limitedLinear',)
SCHEME_ITEMS = {
    'pressureVelocityCouplingScheme': ('SIMPLE', 'SIMPLEC'),
    'discretizationSchemeTime': ('firstOrderImplicit', 'secondOrderImplicit', 'localEuler'),
    'discretizationSchemePressure': ('linear',),
    'discretizationSchemeMomentum': _TVD + ('vanLeerV', 'limitedLinearV', 'LUST', 'vanAlbadaV',
                                            'secondOrderUpwindGradU'),
    'discretizationSchemeEnergy': _TVD + ('vanLeer', 'vanAlbada'),
    'discretizationSchemeTurbulence': _TVD + ('vanLeer', 'vanAlbada'),
    'discretizationSchemeVolumeFraction': _UPWIND,
    'discretizationSchemeScalar': _UPWIND + ('vanLeer', 'limitedLinear'),
    'discretizationSchemeSpecies': ('firstOrderUpwind', 'vanLeer', 'limitedLinear', 'limitedLinear01'),
}
# the first item is the default and keeps the element out of the store
OPTIONAL_SCHEMES = (('gradientLimiter', ('none', 'cellLimited', 'cellMDLimited')),
                    ('pressureFlux', ('auto', 'limitedLinear')),
                    ('fluxScheme', ('Kurganov', 'Tadmor')))
URF = (('underRelaxationFactorPressure', 'pressure', 'Under-Relaxation Factor Pressure'),
       ('underRelaxationFactorPressureFinal', 'pressureFinal', 'Under-Relaxation Factor Pressure Final'),
       ('underRelaxationFactorMomentum', 'momentum', 'Under-Relaxation Factor Momentum'),
       ('underRelaxationFactorMomentumFinal', 'momentumFinal', 'Under-Relaxation Factor Momentum Final'),
       ('underRelaxationFactorEnergy', 'energy', 'Under-Relaxation Factor Energy'),
       ('underRelaxationFactorEnergyFinal', 'energyFinal', 'Under-Relaxation Factor Energy Final'),
       ('underRelaxationFactorTurbulence', 'turbulence', 'Under-Relaxation Factor Turbulence'),
       ('underRelaxationFactorTurbulenceFinal', 'turbulenceFinal', 'Under-Relaxation Factor Turbulence Final'),
       ('underRelaxationFactorDensity', 'density', 'Under-Relaxation Factor Density'),
       ('underRelaxationFactorDensityFinal', 'densityFinal', 'Under-Relaxation Factor Density Final'),
       ('underRelaxationFactorVolumeFraction', 'volumeFraction', 'Under-Relaxation Factor Volume Fraction'),
       ('underRelaxationFactorVolumeFractionFinal', 'volumeFractionFinal',
        'Under-Relaxation Factor Volume Fraction Final'),
       ('underRelaxationFactorScalar', 'scalar', 'Under-Relaxation Scalar'),
       ('underRelaxationFactorScalarFinal', 'scalarFinal', 'Under-Relaxation Scalar Final'),
       ('underRelaxationFactorSpecies', 'species', 'Under-Relaxation Species'),
       ('underRelaxationFactorSpeciesFinal', 'speciesFinal', 'Under-Relaxation Species Final'))
LOOP = (('maxIterationsPerTimeStep', 'Max Iterations per Time Step'),
        ('numberOfCorrectors', 'Number of Correctors'),
        ('numberOfNonOrthogonalCorrectors', 'Number of Non-orthogonal Correctors'))
CONVERGENCE = (('pressure', 'Pressure'), ('density', 'Density'), ('momentum', 'Momentum'), ('energy', 'Energy'),
               ('turbulence', 'Turbulence'), ('volumeFraction', 'Volume Fraction'), ('scalar', 'Scalar'),
               ('species', 'Species'))
MULES_LEAVES = (('mulesTolerance', 'MULES Tolerance'), ('mulesExtremaCoeff', 'MULES Extrema Coefficient'))
MULES_EXTRA_LEAVES = (('mulesSmoothingCoeff', 'MULES Smoothing Coefficient'),
                      ('mulesBoundaryExtremaCoeff', 'MULES Boundary Extrema Coefficient'),
                      ('vDotResidualAlpha', 'Residual Alpha For Phase Change'))
# (store leaf, control): the counts with an Automatic tick (NUM-D4b)
ALPHA_COUNTS = (('maxIterationsPerTimeStep', 'multiphaseMaxIterationsPerTimeStep'),
                ('numberOfCorrectors', 'multiphaseNumberOfCorrectors'),
                ('numberOfMulesIterations', 'numberOfMulesIterations'))
GLOBAL_BOUNDS = 'mulesGlobalBounds'
ALPHA_LEAVES = tuple(l for l, _c in ALPHA_COUNTS) + (GLOBAL_BOUNDS,)
_MULES_DICT_LEAVES = ('mulesTolerance', 'mulesExtremaCoeff', 'mulesSmoothingCoeff', 'mulesBoundaryExtremaCoeff')
_FALLBACK_SHIPPED = {'maxIterationsPerTimeStep': '1', 'numberOfCorrectors': '1',
                     'numberOfMulesIterations': '3', 'mulesGlobalBounds': 'false'}
MULES_VARIANT = 'useSemiImplicitMules'
WRITE_SWITCHES = ('relaxationFactors', 'potentialFlow')
SUB_CYCLES_TEXT = 'Enter a whole number, or a Function1 such as "polynomial (0 4)".'

LINES = (tuple(c for _a, c in REFERENCE_AXES) + ('referencePressureValue',) + DENSITY_LIMITS + NUMERIC_CONTROLS
         + ('correctorTolerance', 'accelerationFactor', 'structuralCorrectors', 'limitedLinearCoefficient')
         + tuple(c for c, _l, _t in URF) + ('limitingFactor',) + tuple(n for n, _t in LOOP)
         + ('multiphaseMaxIterationsPerTimeStep', 'multiphaseNumberOfCorrectors',
            'phaseInterfaceCompressionFactor', 'numberOfMulesIterations') + ALPHA_ITERATIONS
         + tuple(l for l, _t in MULES_LEAVES + MULES_EXTRA_LEAVES)
         + tuple(f'{k}{v[0].upper()}{v[1:]}' for v, _l in CONVERGENCE for k in ('absolute', 'relative'))
         + ('radiationIntensityResidual', 'incidentRadiationResidual', 'underRelaxationFactorRadiation'))
COMBOS = (('pressureVelocityCouplingScheme',) + SOLUTION_CONTROLS + ('pressureReferenceMode', 'compactNormalStress',
          'discretizationSchemeTime', 'discretizationSchemePressure') + tuple(c for c, _l, _t in SCHEMES)
          + tuple(l for l, _i in OPTIONAL_SCHEMES))
CHECKS = ('useMomentumPredictor', 'checkMeshCourantNo') + tuple('writeSwitch_' + l for l in WRITE_SWITCHES) + (
    'implicitPhasePressure', GLOBAL_BOUNDS, 'alphaClip', 'alphaApplyPrevCorr') + tuple(l + 'Automatic' for l in ALPHA_LEAVES) + (
    MULES_VARIANT + 'Automatic', 'convergenceCriteriaUseInTransient', 'mulesSemiImplicit', 'mullesExplicit')
GROUPS = ('improveStability', 'convergenceCriteria')
BUTTONS = ('linearSolvers', 'resetButton', 'schemeOverridesButton', 'relaxationOverridesButton', 'advanced',
           'regionNumericsButton')
KEYS = LINES + COMBOS + CHECKS + GROUPS
BOOLEAN_KEYS = frozenset(CHECKS + GROUPS)
CHOICES = dict(SCHEME_ITEMS, **{n: TRISTATE for n in SOLUTION_CONTROLS},
               pressureReferenceMode=('cell', 'point'), compactNormalStress=('true', 'false'),
               **{l: i for l, i in OPTIONAL_SCHEMES})


def _conv(variable, kind):
    return f'{kind}{variable[0].upper()}{variable[1:]}'


# ----------------------------------------------------------------------------- helpers
def _get(db, xpath, fallback=None):
    try:
        return db.getValue(xpath)
    except LookupError:
        return fallback


def template(rel):
    """FA-A13-5: a numericalConditions default as the new-project template has it."""
    return (template_element(rel).text or '').strip()


def template_element(rel):
    from foamflow.coredb.migrate import _defaultConfig
    if rel.startswith('multiphase/'):
        # MRMP / FF-0841: the multiphase numerics are per region (regions/region/multiphase/numerics); a
        # new region's element (RegionDB.newRegionMultiphaseElement) is the new-project default now.
        from foamflow.coredb.region_db import newRegionMultiphaseElement
        element = newRegionMultiphaseElement().find(
            'f:numerics/' + '/'.join('f:' + p for p in rel.split('/')[1:]), {'f': 'https://foamflow.org'})
        if element is None:
            raise LookupError('regions/region/multiphase/numerics/' + rel.split('/', 1)[1])
        return element
    element = _defaultConfig().find('f:numericalConditions/' + '/'.join('f:' + p for p in rel.split('/')),
                                    {'f': 'https://foamflow.org'})
    if element is None:
        raise LookupError('numericalConditions/' + rel)
    return element


def shipped(leaf):
    """The shipped default of an Automatic leaf (NUM-D4b)."""
    try:
        return template('multiphase/' + leaf) or _FALLBACK_SHIPPED[leaf]
    except Exception:
        return _FALLBACK_SHIPPED[leaf]


def normalize_scalar(value):
    """'.5' -> '0.5', '-.5' -> '-0.5', '+.5' -> '0.5' (OpenFOAM reads none of them)."""
    text = (value or '').strip()
    if text.startswith('+.'):
        return '0' + text[1:]
    if text.startswith('-.'):
        return '-0' + text[1:]
    if text.startswith('.'):
        return '0' + text
    return text


def _is_euler():
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        return bool(is_multiphase_euler(rname=mp_region()))
    except Exception:
        return False


# ----------------------------------------------------------------------------- case facts
def facts(db) -> dict:
    """What the page's load asks of the case (shown / enabled decisions)."""
    import foamflow.openfoam.solver as solver
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    f = {'transient': GeneralDB.isTimeTransient(), 'energy': ModelsDB.isEnergyModelOn(),
         'turbulence': TurbulenceModelsDB.getModel() not in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR)}
    multiphase = RegionDB.isMultiphaseRegion(mp_region(db), db)   # MRMP: the page's multiphase region
    if not multiphase:
        try:
            multiphase = any(RegionDB.getSecondaryMaterials(r) for r in db.getRegions())
        except Exception as error:  # noqa: BLE001 - FF-H1216: a missing list is no materials; any other fault is reported
            _probe_failed(error, 'the secondary materials of the regions', absent=(LookupError,))
    if not multiphase:
        try:
            cmd = solver.findSolver()
            multiphase = cmd is not None and getattr(cmd, 'solver_module', '') == 'multiphaseEuler'
        except Exception as error:  # noqa: BLE001 - FF-H1216: no solver resolves yet is quiet; any other fault is reported
            _probe_failed(error, 'the solver module (multiphaseEuler test)', absent=(solver.SolverNotFound,))
    f['multiphase'] = bool(multiphase)
    f['scalar'] = bool(db.getUserDefinedScalars())
    f['species'] = ModelsDB.isSpeciesModelOn()
    f['pimple'] = bool(f['transient'] or solver.allRoundSolver())
    try:
        f['structural'] = bool(solver.is_structural_solid())
    except Exception:
        f['structural'] = False
    f['film'] = bool(ModelsDB.isFilmModelOn() or ModelsDB.isFilmRegion(''))
    f['compressible'] = GeneralDB.isCompressible()
    try:
        radiation = ModelsDB.getRadiationModel(db)
    except Exception:
        radiation = None
    f['fvdom'] = radiation == RadiationModel.FVDOM
    f['p1'] = radiation == RadiationModel.P1
    try:
        f['shock'] = bool(solver.is_density_based())
    except Exception:
        f['shock'] = False
    corr = True
    try:
        corr = getattr(solver.findSolver(_mp_solver_region(db)), 'solver_module', None) not in (
            'incompressibleMultiphaseVoF', 'compressibleMultiphaseVoF')
    except Exception as error:  # noqa: BLE001 - FF-H1216: as the page (DFX-A4), the rows stay offered
        _probe_failed(error, 'the solver module (multiphase correctors)', absent=(solver.SolverNotFound,))
    f['multiphase_correctors'] = corr
    f['euler'] = _is_euler() if len(db.getRegions()) < 2 else RegionDB.isEulerEulerRegion(mp_region(db), db)
    try:
        f['multi_region'] = bool(RegionDB.isMultiRegion())
    except Exception:
        f['multi_region'] = False
    try:
        f['region_numerics'] = bool(RegionDB.isMultiRegion() or ModelsDB.isFilmRegion(''))
    except Exception:
        f['region_numerics'] = False
    try:
        f['vof'] = 'vof' in (solver.findSolver(_mp_solver_region(db)).physics_family or '').lower()
    except Exception:
        f['vof'] = False
    try:
        f['solver_family'] = RegionDB.getSolverFamily(mp_region(db), db)   # MRMP: per region
    except Exception:
        f['solver_family'] = ''
    try:
        from foamflow.openfoam.boundary_conditions.Phi import potentialFlowEnabled
        f['hybrid'] = any(potentialFlowEnabled(r) for r in (db.getRegions() or ['']))
    except Exception:
        f['hybrid'] = False
    try:
        from foamflow.openfoam.system.fv_solution import strict_alpha_applies
        f['alpha_offered'] = bool(strict_alpha_applies(mp_region(db)))
    except Exception:
        f['alpha_offered'] = False
    f['mules_auto_offered'] = _mules_rule_applies(db)
    return f


def _mules_rule_applies(db):
    try:
        from foamflow.openfoam.system import fv_solution
        if not _is_euler():
            return False
        return any(fv_solution.stationary_phase_drops_mules(r) for r in (db.getRegions() or ['']))
    except Exception:
        return False


def time_items(f) -> tuple:
    """FF-0130: no Local Euler on a structural case."""
    items = SCHEME_ITEMS['discretizationSchemeTime']
    return tuple(i for i in items if i != 'localEuler') if f['structural'] else items


# ----------------------------------------------------------------------------- the load
def _stored_is_users(db, leaf):
    """NUM-D4b: is the stored value the user's own (no Automatic tick)?"""
    from foamflow.openfoam.system.fv_solution import alpha_value_user_set
    marked = alpha_value_user_set(db, leaf, mp_region(db))
    if marked is not None:
        return marked
    xp = f'{_mpn()}/{leaf}'
    try:
        value = str(db.getValue(xp) or '').strip() if db.exists(xp) else ''
    except Exception:
        value = ''
    if leaf == 'maxIterationsPerTimeStep':
        try:
            if (db.getValue(f'{_mpn()}/subCyclesFunction') or '').strip():
                return True
        except LookupError:
            pass
        except Exception as error:  # noqa: BLE001 - FF-H1216: reported; the stored-value test decides
            _probe_failed(error, 'the stored sub-cycles function')
    if leaf == GLOBAL_BOUNDS:
        return value.lower() == 'true'
    ship = shipped(leaf)
    try:
        return float(value) != float(ship)
    except (TypeError, ValueError):
        return bool(value) and value != ship


def _pick(value, items):
    return value if value in items else items[0]


def read(db, f=None) -> dict:
    """The values the page shows after its load (Automatic values filled)."""
    from foamflow.coredb.write_switches import isOn
    f = f or facts(db)
    v = {}
    v['pressureVelocityCouplingScheme'] = db.getValue(NC + '/pressureVelocityCouplingScheme')
    v['useMomentumPredictor'] = _momentum_predictor(db)  # FF-1117b: absent = the module's v13 default
    for name in SOLUTION_CONTROLS:
        v[name] = _pick(_get(db, f'{NC}/solutionControls/{name}', 'default') or 'default', TRISTATE)
    mode = _get(db, NC + '/solutionControls/pressureReferenceMode', 'cell')
    v['pressureReferenceMode'] = _pick(mode or 'cell', ('cell', 'point'))
    for axis, name in REFERENCE_AXES:
        v[name] = _get(db, f'/referenceValues/referencePressureLocation/{axis}', '0')
    v['referencePressureValue'] = _get(db, '/referenceValues/pressure', '0')
    for leaf in DENSITY_LIMITS + NUMERIC_CONTROLS:
        v[leaf] = _get(db, f'{NC}/solutionControls/{leaf}', '') or ''
    for leaf in ALPHA_ITERATIONS:
        v[leaf] = _get(db, f'{_mpn()}/{leaf}', '') or ''
    for leaf, name, fallback in (('correctorTolerance', 'correctorTolerance', '0'),
                                 ('accelerationFactor', 'accelerationFactor', '1'),
                                 ('correctors', 'structuralCorrectors', '1')):
        v[name] = _get(db, f'{NC}/structuralSolid/{leaf}', fallback) or fallback
    compact = _get(db, NC + '/structuralSolid/compactNormalStress', 'true')
    v['compactNormalStress'] = 'true' if str(compact).lower() in ('true', 'yes', 'on', '1') else 'false'
    time = db.getValue(NC + '/discretizationSchemes/time')
    v['discretizationSchemeTime'] = time if time in time_items(f) else None
    v['discretizationSchemePressure'] = 'linear'
    for control, leaf, _label in SCHEMES:
        value = db.getValue(f'{NC}/discretizationSchemes/{leaf}')
        if control == 'discretizationSchemeSpecies' and value == 'secondOrderUpwind':   # FA-RP4-6
            value = 'limitedLinear'
        v[control] = _pick(value, scheme_items(f, control))
    v['limitedLinearCoefficient'] = _get(db, NC + '/discretizationSchemes/limitedLinearCoefficient', '1')
    for leaf, items in OPTIONAL_SCHEMES:
        v[leaf] = _pick(_get(db, f'{NC}/discretizationSchemes/{leaf}'), items)
    for control, leaf, _label in URF:
        v[control] = db.getValue(f'{NC}/underRelaxationFactors/{leaf}')
    v['limitingFactor'] = _get(db, NC + '/highOrderTermRelaxation/relaxationFactor', '')  # UF-B
    v['improveStability'] = db.getAttribute(NC + '/highOrderTermRelaxation', 'disabled') == 'false'
    for name, _label in LOOP:
        v[name] = db.getValue(f'{NC}/{name}')
    v['multiphaseMaxIterationsPerTimeStep'] = _get(db, _mpn() + '/maxIterationsPerTimeStep', '1')
    fn = (_get(db, _mpn() + '/subCyclesFunction', '') or '').strip()
    if fn:
        v['multiphaseMaxIterationsPerTimeStep'] = fn
    v['multiphaseNumberOfCorrectors'] = _get(db, _mpn() + '/numberOfCorrectors', '1')
    semi = _get(db, _mpn() + '/useSemiImplicitMules', 'true') == 'true'
    v['mulesSemiImplicit'], v['mullesExplicit'] = semi, not semi
    v['phaseInterfaceCompressionFactor'] = _get(db, _mpn() + '/phaseInterfaceCompressionFactor', '')  # UF-B
    v['numberOfMulesIterations'] = _get(db, _mpn() + '/numberOfMulesIterations', '3')
    v['implicitPhasePressure'] = str(_get(db, _mpn() + '/implicitPhasePressure', 'false')).strip().lower() \
        == 'true'
    for leaf, _label in MULES_LEAVES + MULES_EXTRA_LEAVES:
        v[leaf] = (_get(db, f'{_mpn()}/{leaf}', '') or '').strip()
    v[GLOBAL_BOUNDS] = str(_get(db, f'{_mpn()}/{GLOBAL_BOUNDS}', 'false')).strip().lower() == 'true'
    v['alphaClip'] = str(_get(db, _mpn() + '/alphaClip', 'true')).strip().lower() != 'false'
    v['checkMeshCourantNo'] = str(_get(db, NC + '/checkMeshCourantNo', 'false')).strip().lower() == 'true'
    v['incidentRadiationResidual'] = (_get(db, NC + '/convergenceCriteria/G', '') or '').strip()
    for leaf in WRITE_SWITCHES:
        v['writeSwitch_' + leaf] = isOn(db, leaf)
    if f['hybrid']:
        v['writeSwitch_potentialFlow'] = True
    xp = NC + '/convergenceCriteria/useInTransient'
    v['convergenceCriteriaUseInTransient'] = bool(db.exists(xp)) and str(db.getValue(xp)).strip().lower() == 'true'
    for variable, _label in CONVERGENCE:
        for kind in ('absolute', 'relative'):
            v[_conv(variable, kind)] = db.getValue(f'{NC}/convergenceCriteria/{variable}/{kind}')
    v['radiationIntensityResidual'] = _get(db, NC + '/convergenceCriteria/radiationIntensity', '') or ''
    v['convergenceCriteria'] = not _all_criteria_zero(v)
    for leaf in ALPHA_LEAVES:
        v[leaf + 'Automatic'] = not _stored_is_users(db, leaf)
    from foamflow.openfoam.system.fv_solution import alpha_value_user_set
    v[MULES_VARIANT + 'Automatic'] = alpha_value_user_set(db, MULES_VARIANT, mp_region(db)) is not True
    ctx = context(db, f, v)
    refresh(v, ctx)
    _show_mules_variant(v, ctx)
    return v


def _all_criteria_zero(v) -> bool:
    for variable, _label in CONVERGENCE:
        try:
            if float(str(v[_conv(variable, 'absolute')]).strip() or 0) != 0.0:
                return False
        except ValueError:
            return False
    return True


def context(db, f=None, v=None) -> dict:
    """What the page remembers from its load (see the module text)."""
    f = f or facts(db)
    stored = {l for l, _i in OPTIONAL_SCHEMES if db.exists(f'{NC}/discretizationSchemes/{l}')}
    semi = _get(db, _mpn() + '/useSemiImplicitMules', 'true') == 'true'    # the stored variant
    return {'optional_schemes_stored': stored, 'phase_pressure_offered': f['euler'], 'euler': f['euler'],
            'alpha_offered': f['alpha_offered'], 'alpha_edited': set(),
            'mules_auto_offered': f['mules_auto_offered'], 'mules_edited': False, 'mules_stored': semi}


def offered(db, f=None, v=None) -> dict:
    """{control: [shown, enabled]} after the page's load, with its collapsible
    groups opened. A person can change a control that is shown and enabled."""
    f = f or facts(db)
    v = v if v is not None else read(db, f)
    st = f['structural']
    o = {}

    def put(names, shown, enabled=True):
        for n in (names if isinstance(names, (tuple, list)) else (names,)):
            o[n] = [bool(shown), bool(enabled)]
    scg = f['pimple'] and not st
    lts = lts_on(db, v['discretizationSchemeTime'], f['transient'])  # O1: steady LTS too
    put(tuple(c for _a, c in REFERENCE_AXES), scg, v['pressureReferenceMode'] == 'point')
    put(('referencePressureValue', 'algorithmMaxCo', 'outerCorrectorResidualControl', 'pressureReferenceCell',
         'checkMeshCourantNo', 'pressureReferenceMode', 'correctPhi', 'moveMeshOuterCorrectors', 'correctMeshPhi',
         'transportCorrectionFinal', 'transportPredictionFirst', 'simpleRho', 'flow', 'thermophysics', 'models'),
        scg)
    put(('faceMomentum', 'dragCorrection', 'VmDdtCorrection'), scg and f['euler'])
    put('energyCorrectors', scg and (f['euler'] or f['multi_region']))
    put(('algorithmMaxDeltaT', 'algorithmMinDeltaT'), scg and lts)
    put(('alphaSpreadMin', 'alphaSpreadMax', 'alphaSpreadDiff'), scg and lts and f['vof'])
    put('filmResidualControl', scg and f['film'])
    put(DENSITY_LIMITS, False)                                    # FA-RG-11
    put(('correctorTolerance', 'accelerationFactor', 'structuralCorrectors', 'compactNormalStress'), st)
    put(('limitedLinearCoefficient', 'gradientLimiter', 'discretizationSchemeMomentum'), True)
    put('pressureFlux', f['compressible'])
    put('fluxScheme', f['shock'])
    put('discretizationSchemeTime', True, f['transient'])
    put('discretizationSchemePressure', False)                    # FA-RG-4
    for control, flag in (('Energy', 'energy'), ('Turbulence', 'turbulence'), ('VolumeFraction', 'multiphase'),
                          ('Scalar', 'scalar'), ('Species', 'species')):
        put('discretizationScheme' + control, True, f[flag])
    for control, leaf, _label in URF:
        flag = {'energy': 'energy', 'turbulence': 'turbulence', 'volumeFraction': 'multiphase',
                'scalar': 'scalar', 'species': 'species'}.get(leaf.replace('Final', ''))
        put(control, True, f[flag] if flag else True)
    put('improveStability', not st)
    put('limitingFactor', not st, v['improveStability'])
    put(tuple(n for n, _l in LOOP) + ('pressureVelocityCouplingScheme', 'useMomentumPredictor'), not st)
    mpg = f['multiphase'] and not st
    put(('multiphase', 'multiphaseMaxIterationsPerTimeStep', 'phaseInterfaceCompressionFactor',
         'numberOfMulesIterations', 'mulesSemiImplicit', 'mullesExplicit', GLOBAL_BOUNDS)
        + tuple(l for l, _t in MULES_LEAVES) + ('mulesSmoothingCoeff', 'mulesBoundaryExtremaCoeff'), mpg)
    put('multiphaseNumberOfCorrectors', mpg and f['multiphase_correctors'])
    spread = f['solver_family'] in ('incompressibleVoF', 'compressibleVoF') and lts
    put(ALPHA_ITERATIONS, mpg and spread)
    put('vDotResidualAlpha', mpg and f['solver_family'] in ('compressibleVoF', 'multiphaseEuler'))
    put('implicitPhasePressure', mpg, f['euler'])
    put('alphaClip', mpg and f['euler'])
    put(tuple(l + 'Automatic' for l in ALPHA_LEAVES), mpg and f['alpha_offered'])
    put(MULES_VARIANT + 'Automatic', mpg and f['mules_auto_offered'])
    put(('writeSwitch_relaxationFactors',), True)
    put('writeSwitch_potentialFlow', True, not f['hybrid'])
    pimple, tr = f['pimple'], f['transient']
    rows = {'pressure': (True, True, pimple), 'momentum': (True, True, pimple),
            'density': (f['compressible'], f['compressible'], pimple and f['compressible']),
            'energy': (f['energy'], f['energy'], pimple and f['energy']),
            'turbulence': (f['turbulence'], f['turbulence'], pimple and f['turbulence']),
            'volumeFraction': (f['multiphase'], f['multiphase'], f['multiphase']),
            'scalar': (f['scalar'], f['scalar'], pimple and f['scalar']),   # FF-0378
            'species': (f['species'], f['species'], f['species'])}
    for variable, (row, absolute, relative) in rows.items():
        put(_conv(variable, 'absolute'), row, absolute)
        put(_conv(variable, 'relative'), row and tr, relative)
    put('radiationIntensityResidual', f['fvdom'])
    put('incidentRadiationResidual', f['p1'])
    put('convergenceCriteriaUseInTransient', tr and v['convergenceCriteria'])
    put('convergenceCriteria', True)
    put(BUTTONS[:-1], True)
    put('regionNumericsButton', f['region_numerics'])
    return o


# ----------------------------------------------------------------------------- the Automatic ticks
def _auto(v, ctx, leaf):
    return bool(ctx['alpha_offered']) and bool(v[leaf + 'Automatic'])


def _writer_builds_mules(v, ctx, with_global_bounds=True):
    if any(str(v[l]).strip() for l in _MULES_DICT_LEAVES):
        return True
    return with_global_bounds and not _auto(v, ctx, GLOBAL_BOUNDS) and bool(v[GLOBAL_BOUNDS])


def refresh(v, ctx):
    """Show, for every Automatic value, what the writer will write (NUM-D4b)."""
    if not ctx['alpha_offered']:
        return
    from foamflow.openfoam.system.fv_solution import STRICT_ALPHA_DEFAULTS
    for leaf, control in ALPHA_COUNTS:
        if not _auto(v, ctx, leaf):
            continue
        value = STRICT_ALPHA_DEFAULTS[leaf]
        if leaf == 'numberOfMulesIterations' and _writer_builds_mules(v, ctx):
            value = shipped(leaf)
        v[control] = value
    if _auto(v, ctx, GLOBAL_BOUNDS):
        v[GLOBAL_BOUNDS] = not _writer_builds_mules(v, ctx, with_global_bounds=False)


def _show_mules_variant(v, ctx):
    """DFX-A9: the radios show explicit MULES while the tick is automatic."""
    if ctx['mules_auto_offered'] and v[MULES_VARIANT + 'Automatic']:
        v['mulesSemiImplicit'], v['mullesExplicit'] = False, True
    elif ctx['mules_stored'] is not None:
        v['mulesSemiImplicit'], v['mullesExplicit'] = bool(ctx['mules_stored']), not ctx['mules_stored']


def apply_edits(v, ctx, changes: dict):
    """A person's edits, in the order given, with the page's side effects:
    typing a count or clicking MULES Global Bounds unticks its Automatic box,
    picking a MULES variant unticks the variant's, ticking an Automatic box
    shows the automatic value again."""
    counts = {c: l for l, c in ALPHA_COUNTS}
    for key, value in changes.items():
        if key in ('mulesSemiImplicit', 'mullesExplicit'):
            semi = bool(value) if key == 'mulesSemiImplicit' else not bool(value)
            v['mulesSemiImplicit'], v['mullesExplicit'] = semi, not semi
            ctx['mules_edited'] = True
            ctx['mules_stored'] = semi
            v[MULES_VARIANT + 'Automatic'] = False
            continue
        v[key] = value
        if key in counts:
            ctx['alpha_edited'].add(counts[key])
            v[counts[key] + 'Automatic'] = False
        elif key == GLOBAL_BOUNDS:
            ctx['alpha_edited'].add(GLOBAL_BOUNDS)
            v[GLOBAL_BOUNDS + 'Automatic'] = False
        elif key == MULES_VARIANT + 'Automatic':
            _show_mules_variant(v, ctx)
        if key in counts or key == GLOBAL_BOUNDS or key in _MULES_DICT_LEAVES or (
                key.endswith('Automatic') and key != MULES_VARIANT + 'Automatic'):
            refresh(v, ctx)


def defaults(f=None) -> dict:
    """The values Reset to Defaults puts on the page (the new-project
    template, FA-A13-5); controls it leaves alone are not named."""
    t = template
    d = {'pressureVelocityCouplingScheme': t('pressureVelocityCouplingScheme'),
         'useMomentumPredictor': _momentum_predictor_default(),  # FF-1117b: the module's v13 default
         **{n: 'default' for n in SOLUTION_CONTROLS}, 'pressureReferenceMode': 'cell',
         'discretizationSchemeTime': t('discretizationSchemes/time'),
         'discretizationSchemePressure': t('discretizationSchemes/pressure')}
    for control, leaf, _label in SCHEMES:
        d[control] = _offered_default(control, t('discretizationSchemes/' + leaf))   # FF-0376
    for control, leaf, _label in URF:
        d[control] = t('underRelaxationFactors/' + leaf)
    d['limitingFactor'] = t('highOrderTermRelaxation/relaxationFactor')
    d['improveStability'] = template_element('highOrderTermRelaxation').get('disabled') == 'false'
    for name, _label in LOOP:
        d[name] = t(name)
    d['multiphaseMaxIterationsPerTimeStep'] = t('multiphase/maxIterationsPerTimeStep')
    d['multiphaseNumberOfCorrectors'] = t('multiphase/numberOfCorrectors')
    semi = t('multiphase/useSemiImplicitMules') == 'true'
    d['mulesSemiImplicit'], d['mullesExplicit'] = semi, not semi
    d['phaseInterfaceCompressionFactor'] = t('multiphase/phaseInterfaceCompressionFactor')
    d['numberOfMulesIterations'] = t('multiphase/numberOfMulesIterations')
    d['implicitPhasePressure'] = False
    for leaf, _label in MULES_LEAVES + MULES_EXTRA_LEAVES:
        d[leaf] = ''
    d[GLOBAL_BOUNDS] = False
    d['alphaClip'] = True
    d['checkMeshCourantNo'] = False
    d['incidentRadiationResidual'] = ''
    d['convergenceCriteriaUseInTransient'] = False
    for leaf in ALPHA_LEAVES:
        d[leaf + 'Automatic'] = True
    d[MULES_VARIANT + 'Automatic'] = True
    for leaf in WRITE_SWITCHES:
        d['writeSwitch_' + leaf] = True
    for variable, _label in CONVERGENCE:
        for kind in ('absolute', 'relative'):
            d[_conv(variable, kind)] = t(f'convergenceCriteria/{variable}/{kind}')
    return d


def reset(v, ctx, f=None) -> bool:
    """Reset to Defaults on the page's values (the save is separate).

    The page applies the defaults in the order of :func:`defaults`. A
    coupling or scheme choice whose default the page does not offer stops it
    there (its ``setCurrentData`` raises KeyError): the values after it, and
    what the page remembers, stay as they were, and False is returned. The
    template's species default secondOrderUpwind is not offered (FA-RP4-6):
    :func:`defaults` gives limitedLinear for it, as a load shows it, so the
    Reset completes (FF-0376, S4c defect D1)."""
    d = defaults(f)
    for key, value in d.items():
        if key == 'discretizationSchemeTime':
            v[key] = value if f is None or value in time_items(f) else None    # findData: -1
            continue
        if key in CHOICES and value not in CHOICES[key]:
            if key == 'pressureVelocityCouplingScheme' or key.startswith('discretizationScheme'):
                return False
            value = CHOICES[key][0]                   # setCurrentIndex(max(0, -1)): the first item
        v[key] = value
    ctx['alpha_edited'] = set()
    refresh(v, ctx)
    ctx['mules_edited'] = False
    ctx['mules_stored'] = v['mulesSemiImplicit']
    _show_mules_variant(v, ctx)
    return True


# ----------------------------------------------------------------------------- the save
def _message(title, text, fatal):
    return {'title': title, 'text': text, 'fatal': fatal}


def sub_cycles(text):
    """GG-103: (count, function, refused) of the sub-cycle box."""
    sub = (text or '').strip()
    function = ''
    if sub and not sub.isdigit():
        if any(c in sub for c in ';{}"\n\r') or sub.count('(') != sub.count(')') or not sub[0].isalpha():
            return sub, '', True
        function, sub = sub, '1'
    return sub, function, False


def save_plan(db, v, ctx) -> dict:
    """The page's save: ``{'items': [...], 'messages': [...], 'refused': bool}``.
    The checks run in the page's order; a refused save has no items to write
    and its last message is the refusal. Messages that are not fatal (a MULES
    number or a G residual that is not a number: that leaf is skipped; the
    sub-cycle warning) are shown and the save goes on."""
    from foamflow.coredb.numerical_db import NumericalDB
    from foamflow.openfoam.system.writers.fv_solution_writers import film_residual_control_error
    items, messages = [], []

    def refuse(title, text):
        messages.append(_message(title, text, True))
        return {'items': [], 'messages': messages, 'refused': True}

    def put(xpath, value, label):
        items.append(('append', xpath, value, label))

    def add(parent, leaf, value, label=None):
        items.append(('add', parent, f'<{leaf} {NS}>{value}</{leaf}>', label))

    error = film_residual_control_error(v['filmResidualControl'])
    if error:
        return refuse('Film Residual Control', error)

    put(NC + '/pressureVelocityCouplingScheme', v['pressureVelocityCouplingScheme'],
        'Pressure-Velocity Coupling Scheme')
    items.append(('optional', NC + '/useMomentumPredictor', 'true' if v['useMomentumPredictor'] else 'false', 'Use Momentum Predictor', ('true' if _momentum_predictor_default(db) else 'false',)))  # FF-1117b
    for name in SOLUTION_CONTROLS:
        items.append(('optional', f'{NC}/solutionControls/{name}', v[name] or 'default', name, ('default',)))
    items.append(('optional', NC + '/solutionControls/pressureReferenceMode', v['pressureReferenceMode'] or 'cell',
                  'Pressure Reference Mode', ('cell',)))
    for axis, control in REFERENCE_AXES:
        if v[control].strip():
            put(f'/referenceValues/referencePressureLocation/{axis}', v[control].strip(),
                'Reference Pressure Location' + f' {axis}')
    if v['referencePressureValue'].strip():
        put('/referenceValues/pressure', v['referencePressureValue'].strip(), 'Reference Pressure')
    for leaf in DENSITY_LIMITS:
        items.append(('optional', f'{NC}/solutionControls/{leaf}', v[leaf].strip(), leaf, ('',)))
    for leaf in ALPHA_ITERATIONS:
        put(f'{_mpn()}/{leaf}', v[leaf].strip(), leaf)
    for leaf in NUMERIC_CONTROLS:
        items.append(('optional', f'{NC}/solutionControls/{leaf}', v[leaf].strip(), leaf, ('',)))

    put(NC + '/structuralSolid/compactNormalStress', v['compactNormalStress'] or 'true', 'Compact Normal Stress')
    for leaf in ('correctorTolerance', 'accelerationFactor'):
        if v[leaf].strip():
            put(f'{NC}/structuralSolid/{leaf}', v[leaf].strip(), leaf)
    corr = v['structuralCorrectors'].strip()
    if db.exists(NC + '/structuralSolid/correctors'):
        if corr:
            put(NC + '/structuralSolid/correctors', corr, 'Correctors')
    elif corr and corr != '1':
        add(NC + '/structuralSolid', 'correctors', corr, 'Correctors')

    put(NC + '/discretizationSchemes/time', v['discretizationSchemeTime'], 'Time Discretization Scheme')
    for control, leaf, label in SCHEMES:          # FA-RG-4: the pressure leaf is not saved
        put(f'{NC}/discretizationSchemes/{leaf}', v[control], label)
    ll = NC + '/discretizationSchemes/limitedLinearCoefficient'
    ll_value = v['limitedLinearCoefficient'].strip() or '1'
    if db.exists(ll):
        put(ll, ll_value, 'Limited Linear Coefficient')
    else:
        add(NC + '/discretizationSchemes', 'limitedLinearCoefficient', ll_value)
    for leaf, choices in OPTIONAL_SCHEMES:        # GG-132 / GG-032 / GG-070
        if leaf in ctx['optional_schemes_stored']:
            put(f'{NC}/discretizationSchemes/{leaf}', v[leaf], leaf)
        elif v[leaf] != choices[0]:
            add(NC + '/discretizationSchemes', leaf, v[leaf])

    for control, leaf, label in URF:
        put(f'{NC}/underRelaxationFactors/{leaf}', v[control], label)
    if v['improveStability']:
        put(NC + '/highOrderTermRelaxation/relaxationFactor', v['limitingFactor'], 'Limiting Factor')
        items.append(('attribute', NC + '/highOrderTermRelaxation', 'disabled', 'false'))
    else:
        items.append(('attribute', NC + '/highOrderTermRelaxation', 'disabled', 'true'))
    for name, label in LOOP:
        put(f'{NC}/{name}', v[name], label)

    # FF-0103 / GG-103: the sub-cycle count, or a Function1 kept verbatim
    sub, function, bad = sub_cycles(v['multiphaseMaxIterationsPerTimeStep'])
    if bad:
        return refuse('Multiphase Sub-Cycles per Time Step', SUB_CYCLES_TEXT)
    put(_mpn() + '/maxIterationsPerTimeStep', sub, 'Multiphase Sub-Cycles per Time Step')
    fn_xpath = _mpn() + '/subCyclesFunction'
    if db.exists(fn_xpath):
        put(fn_xpath, function, 'subCyclesFunction')
    elif function:
        add(_mpn(), 'subCyclesFunction', escape(function))
    put(_mpn() + '/numberOfCorrectors', v['multiphaseNumberOfCorrectors'], 'Multiphase Number of Correctors')
    put(_mpn() + '/useSemiImplicitMules', 'true' if v['mulesSemiImplicit'] else 'false', 'Semi-Implicit MULES')
    put(_mpn() + '/phaseInterfaceCompressionFactor', v['phaseInterfaceCompressionFactor'],
        'Phase Interface Compression Factor')
    put(_mpn() + '/numberOfMulesIterations', v['numberOfMulesIterations'],
        'Number of MULES iterations over the limiter')

    phase_pressure_items(db, v, ctx, items)
    mules_items(db, v, ctx, items, messages)
    extras_items(db, v, items, messages)
    transient_items(db, v, items)
    alpha_auto_items(db, v, ctx, items)
    mules_auto_items(db, v, ctx, items)
    items.append(('switches', 'fvSolution Blocks', {l: bool(v['writeSwitch_' + l]) for l in WRITE_SWITCHES}))

    group_on = bool(v['convergenceCriteria'])
    for variable, label in CONVERGENCE:
        for kind, word in (('absolute', 'Absolute'), ('relative', 'Relative')):
            text = v[_conv(variable, kind)]
            if not group_on or not text.strip():
                text = '0'           # R2-fix A: 0 is "no criterion"
            put(f'{NC}/convergenceCriteria/{variable}/{kind}', normalize_scalar(text),
                f'Convergence Criteria {word} {label}')
    rad = v['radiationIntensityResidual'].strip() if group_on else ''       # GG-033
    rad_xpath = NC + '/convergenceCriteria/radiationIntensity'
    if db.exists(rad_xpath):
        put(rad_xpath, rad, 'radiationIntensity')
    elif rad:
        add(NC + '/convergenceCriteria', 'radiationIntensity', rad)

    # FF-0103 / A3-09: the ddt(alpha) scheme crossed with the sub-cycle count
    conflict = NumericalDB.alphaDdtConflict(db, time=v['discretizationSchemeTime'],
                                            subCycles=v['multiphaseMaxIterationsPerTimeStep'])
    if conflict:
        return refuse('Unsupported Combination', conflict)
    warning = NumericalDB.alphaDdtSubCycleWarning(db, time=v['discretizationSchemeTime'],
                                                  subCycles=v['multiphaseMaxIterationsPerTimeStep'])
    if warning:
        messages.append(_message('Check Sub-Cycles', warning, False))
    return {'items': items, 'messages': messages, 'refused': False}


def phase_pressure_items(db, v, ctx, items):
    """multiphaseEuler's implicitPhasePressure; saved only while offered (P-SET-4)."""
    if not ctx['phase_pressure_offered']:
        return
    xpath = _mpn() + '/implicitPhasePressure'
    value = 'true' if v['implicitPhasePressure'] else 'false'
    if db.exists(xpath):
        items.append(('append', xpath, value, 'Implicit Phase Pressure'))
    elif value == 'true':
        items.append(('add', _mpn(), f'<implicitPhasePressure {NS}>true</implicitPhasePressure>',
                      'Implicit Phase Pressure'))


def _mules_put(db, items, leaf, value, label):
    xpath = f'{_mpn()}/{leaf}'
    if db.exists(xpath):
        items.append(('append', xpath, value, label))
    elif value not in ('', 'false') or leaf == 'alphaClip':
        items.append(('add', _mpn(), f'<{leaf} {NS}>{value}</{leaf}>', label))


def mules_items(db, v, ctx, items, messages):
    """The MULES Limiter group (R2-fix3 S); while globalBounds is Automatic the
    shipped value (off) is stored, not the switched-on state shown."""
    def numbers(leaves):
        for leaf, label in leaves:
            text = str(v[leaf]).strip()
            try:
                if text:
                    float(text)
            except ValueError:
                messages.append(_message(label, 'Enter a number, or leave blank for the default.', False))
                continue
            _mules_put(db, items, leaf, text, label)
    numbers(MULES_LEAVES)
    bounds = False if _auto(v, ctx, GLOBAL_BOUNDS) else bool(v[GLOBAL_BOUNDS])
    _mules_put(db, items, GLOBAL_BOUNDS, 'true' if bounds else 'false', 'MULES Global Bounds')
    numbers(MULES_EXTRA_LEAVES)
    if not ctx['euler']:
        return
    if db.exists(_mpn() + '/alphaClip') or not v['alphaClip']:
        _mules_put(db, items, 'alphaClip', 'true' if v['alphaClip'] else 'false', 'Clip Phase Fractions')


def _extras_put(db, items, parent, leaf, value, label):
    xpath = f'{NC}/{parent}{leaf}'
    if db.exists(xpath):
        items.append(('append', xpath, value, label))
    elif value not in ('', 'false'):
        items.append(('add', f'{NC}/{parent}'.rstrip('/'), f'<{leaf} {NS}>{value}</{leaf}>', label))


def extras_items(db, v, items, messages):
    """checkMeshCourantNo and the P1 G residual (R2-fix4 S); a G residual that
    is not a number is refused and the stored one kept (FA-A79-8)."""
    _extras_put(db, items, '', 'checkMeshCourantNo', 'true' if v['checkMeshCourantNo'] else 'false',
                'Check Mesh Courant Number')
    text = v['incidentRadiationResidual'].strip() if v['convergenceCriteria'] else ''
    try:
        if text and not math.isfinite(float(text)):
            raise ValueError(text)
    except ValueError:
        messages.append(_message('Incident radiation (G)', 'Enter a number, or leave blank for no G residual.',
                                 False))
        return
    _extras_put(db, items, 'convergenceCriteria/', 'G', text, 'G')


def transient_items(db, v, items):
    """NUM-D3: useInTransient (optional; absent = off)."""
    xpath = NC + '/convergenceCriteria/useInTransient'
    value = 'true' if v['convergenceCriteriaUseInTransient'] else 'false'
    if db.exists(xpath):
        items.append(('append', xpath, value, 'Use Criteria in Transient Run'))
    elif value == 'true':
        items.append(('add', NC + '/convergenceCriteria', f'<useInTransient {NS}>true</useInTransient>',
                      'Use Criteria in Transient Run'))


def _marker(db, items, leaf, users):
    tag = leaf + 'UserSet'
    xpath = f'{_mpn()}/{tag}'
    value = 'true' if users else 'false'
    if db.exists(xpath):
        items.append(('append', xpath, value, tag))
    elif users:
        items.append(('add', _mpn(), f'<{tag} {NS}>{value}</{tag}>', tag))


def alpha_auto_items(db, v, ctx, items):
    """NUM-D4b: an Automatic value stores the shipped default and marker false;
    the user's own value is marked true."""
    for leaf in ALPHA_LEAVES:
        if ctx['alpha_offered']:
            users = not v[leaf + 'Automatic']
        elif leaf in ctx['alpha_edited']:
            users = True
        else:
            continue
        if not users and leaf != GLOBAL_BOUNDS:
            items.append(('append', f'{_mpn()}/{leaf}', shipped(leaf), leaf))
        _marker(db, items, leaf, users)


def mules_auto_items(db, v, ctx, items):
    """DFX-A9: the MULES variant's Automatic tick; ticked keeps the stored variant."""
    if ctx['mules_auto_offered']:
        users = not v[MULES_VARIANT + 'Automatic']
    elif ctx['mules_edited']:
        users = True
    else:
        return
    if not users and ctx['mules_stored'] is not None:
        items.append(('append', f'{_mpn()}/{MULES_VARIANT}', 'true' if ctx['mules_stored'] else 'false',
                      'Semi-Implicit MULES'))
    _marker(db, items, MULES_VARIANT, users)


def queue(writer, items):
    """Put the save's items on an ``UnchangedValueSkippingWriter``."""
    from foamflow.coredb.write_switches import queueSave
    for item in items:
        op = item[0]
        if op == 'append':
            writer.append(item[1], item[2], item[3])
        elif op == 'optional':
            writer.appendOptional(item[1], item[2], item[3], absent=item[4])
        elif op == 'add':
            writer.addElement(item[1], item[2], item[3])
        elif op == 'attribute':
            writer.setAttribute(item[1], item[2], item[3])
        elif op == 'switches':
            queueSave(writer, item[1], **item[2])
        else:
            raise ValueError(f'unknown item {op!r}')


# ----------------------------------------------------------------------------- FF-0377
# An unchanged save writes nothing. The load shows a stored species secondOrderUpwind
# as limitedLinear (FA-RP4-6: both are written as limitedLinear, the multivariate
# scheme), so limitedLinear handed back keeps the stored leaf; and the Limited Linear
# Coefficient is created only when it is not the default 1 every reader takes for the
# absent leaf.
_save_plan_rewriting_species = save_plan


def save_plan(db, v, ctx) -> dict:     # noqa: F811
    plan = _save_plan_rewriting_species(db, v, ctx)
    if plan.get('refused'):
        return plan
    species = f'{NC}/discretizationSchemes/species'
    try:
        stored_species = db.getValue(species)
    except LookupError:
        stored_species = None
    ll_parent = NC + '/discretizationSchemes'

    def kept(item):
        if (item[0] == 'append' and item[1] == species and item[2] == 'limitedLinear'
                and stored_species == 'secondOrderUpwind'):
            return False
        if item[0] == 'add' and item[1] == ll_parent and item[2] == f'<limitedLinearCoefficient {NS}>1</limitedLinearCoefficient>':
            return False
        return True
    plan['items'] = [item for item in plan['items'] if kept(item)]
    return plan


save_plan.__wrapped__ = _save_plan_rewriting_species


# ----------------------------------------------------------------------------- FF-0376
def _offered_default(control, value):
    """The template default a scheme combo is reset to, as a load shows it: the
    species default secondOrderUpwind is not a species choice and is shown as
    limitedLinear (FA-RP4-6, :func:`read`), so Reset no longer stops there."""
    if control == 'discretizationSchemeSpecies' and value == 'secondOrderUpwind':
        return 'limitedLinear'
    return value


# FF-0370: the page's factors that go to relaxationFactors/fields
# (fv_solution.py relaxationFactors['fields']: p, p_rgh from pressure, rho from density).
FIELD_FACTOR_CONTROLS = (('underRelaxationFactorPressure', 'pressure (p, p_rgh)'),
                         ('underRelaxationFactorPressureFinal', 'pressure final (pFinal, p_rghFinal)'),
                         ('underRelaxationFactorDensity', 'density (rho)'),
                         ('underRelaxationFactorDensityFinal', 'density final (rhoFinal)'))
_save_plan_without_zero_field_warning = save_plan


def save_plan(db, v, ctx) -> dict:
    """:func:`save_plan` plus FF-0370's warning for a field relaxation factor of 0
    (v13 runs it; GeometricField.C:1567-1581 holds the field at its previous iteration)."""
    plan = _save_plan_without_zero_field_warning(db, v, ctx)
    if plan.get('refused'):
        return plan
    for control, name in FIELD_FACTOR_CONTROLS:
        try:
            value = v.get(control)
            zero = value is not None and float(str(value).strip()) == 0.0
        except (TypeError, ValueError):
            zero = False
        if zero:
            plan['messages'].append(_message(
                'Relaxation Factor', f'Under-relaxation factor {name} is 0: the field is held at its previous '
                'iteration, so the solution does not change. Enter a factor above 0 to let it move.', False))
    return plan


save_plan.__wrapped__ = _save_plan_without_zero_field_warning


# FF-H1216 (owner rule 2026-11-21): a probe of facts() / _stored_is_users() that fails for a
# reason other than the expected absence is reported (log + non-modal notice, as tasks.spawn
# reports), and the page keeps the documented fallback. EOF helper; no line above moves.
def _probe_failed(error, what, absent=()):
    if absent and isinstance(error, absent):
        return
    from foamflow.core_utils import diagnostics
    diagnostics.report_exception(error, context=f'numerics page: {what} could not be read; the default is shown')


# T9 R1 (owner decision): on shockFluid the momentum box offers one option per
# written reconstruct(U) form. limitedLinear wrote limitedLinearV (limitedLinearV
# stays) and secondOrderUpwindGradU wrote linearUpwind grad(rhoU) like
# secondOrderUpwind (that one stays, labelled linearUpwind). v13 limitedLinear.C
# registers limitedLinearV for vectors; linearUpwind.C:124 registers linearUpwind.
SHOCK_MOMENTUM_DROPPED = ('limitedLinear', 'secondOrderUpwindGradU')  # no load-time mapping (no backward compat)


def scheme_items(f, control) -> tuple:
    """The scheme items the box offers on this case."""
    items = SCHEME_ITEMS[control]
    if control == 'discretizationSchemeMomentum' and f and f.get('shock'):
        return tuple(i for i in items if i not in SHOCK_MOMENTUM_DROPPED)
    return items


# T9-W2 (v13 support table, kind scheme; EOF override, no line above moves): the choices the page's
# scheme boxes offer are read through the OpenFOAM v13 support table in the case's solver module
# (commands/numerics/v13_scheme_support.py). The time box: ddt localEuler is offered only where the
# table accepts it; the table refuses it in every module that builds no rDeltaT (solid,
# solidDisplacement, incompressibleDenseParticleFluid, isothermalFilm, film, movingMesh:
# localEulerDdtScheme.H:130, solid.C:91), which replaces the structural-only rule of FF-0130 above
# (solidDisplacement is one of those modules). The scheme boxes: a value the table refuses for the
# module is dropped (none today: every div_scheme row is module '*' and supported).
def time_items(f) -> tuple:  # noqa: F811 -- T9-W2 end-of-file override
    """The time box's items on this case: the ones the v13 support table accepts in its module."""
    from . import v13_scheme_support as _v13
    return _v13.filter_items('discretizationSchemeTime', SCHEME_ITEMS['discretizationSchemeTime'])


_scheme_items_before_v13_table = scheme_items


def scheme_items(f, control) -> tuple:  # noqa: F811 -- T9-W2 end-of-file override
    """The scheme items the box offers on this case, without the ones the v13 table refuses."""
    from . import v13_scheme_support as _v13
    return _v13.filter_items(control, _scheme_items_before_v13_table(f, control))


scheme_items.__wrapped__ = _scheme_items_before_v13_table


# FF-0583 option A (owner decision 2026-11-24; EOF override, no line above moves): a save of the page that
# leaves the ddt time scheme localEuler while a stored motion moves the mesh is accepted with the
# dynamic-mesh warning (rbd_rules.STEADY_MESH_MOTION_WARNING; localEulerDdtScheme.C:692-717 returns a zero
# meshPhi), a message that is not fatal. numerics.page.save and numerics.page.save_shown (the page) both read
# save_plan, so the person and the API get the same message. A refused save adds nothing.
MESH_MOTION_TITLE = 'Mesh Motion'
_save_plan_without_mesh_motion_warning = save_plan


def mesh_motion_messages(db, v) -> list:
    """The not-fatal FF-0583 messages for a save that leaves the time scheme ``v`` localEuler."""
    from foamflow.coredb.numerical_db import NumericalDB
    from ..dynamic_mesh import rbd_rules as rr
    rows = [] if db is None else [o['scheme'] for o in NumericalDB.iterSchemeOverrides(db)
                                  if o.get('family') == 'ddt']
    if not rr.is_local_euler(v.get('discretizationSchemeTime'), rows):
        return []
    try:
        from ..dynamic_mesh import model
        found = rr.stored_steady_motion_warnings(model.shared(), steady=True)
    except Exception:                                    # noqa: BLE001 - no dynamic-mesh model read: no warning
        import logging
        logging.getLogger(__name__).debug('localEuler mesh-motion warning not judged', exc_info=True)
        return []
    out = []
    for where, text in found:
        message = _message(MESH_MOTION_TITLE, f'{where}: {text}' if where else text, False)
        if message not in out:
            out.append(message)
    return out


def save_plan(db, v, ctx) -> dict:     # noqa: F811
    """:func:`save_plan` plus the FF-0583 localEuler mesh-motion warning (not fatal)."""
    plan = _save_plan_without_mesh_motion_warning(db, v, ctx)
    if plan.get('refused'):
        return plan
    plan['messages'].extend(mesh_motion_messages(db, v))
    return plan


save_plan.__wrapped__ = _save_plan_without_mesh_motion_warning


# Step O1 (24-11): a steady case FoamFlow runs by local time stepping (allRoundSolver: the VoF modules,
# multiphaseEuler, driftFlux; density-based) writes ddt localEuler whatever the disabled time combo holds
# (fv_solution_writers.base_ddt_default), and v13 reads the LTS controls from that word alone
# (localEulerDdt.C:37-42). The LTS rows are offered on that case too, not only when the combo says localEuler.
def lts_on(db, time_choice, transient) -> bool:
    """Local time stepping: the time combo's localEuler, or a steady case whose written ddt is localEuler
    (db None: the open case's store, read here so a view does not read it)."""
    if time_choice == 'localEuler':
        return True
    if transient:
        return False
    try:
        from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
        if db is None:
            from foamflow.coredb import coredb
            db = coredb.CoreDB()
        return _effective_ddt_default(db) == 'localEuler'
    except Exception:  # noqa: BLE001 - nothing readable: the combo decides
        return False


# FF-0771 (2026-11-30): a steady fluid case (no PIMPLE loop: not transient, not an all-round solver) writes its
# algorithm block as SIMPLE, and v13 reads these Solution Controls there: singleRegionSolutionControl.C:55-63
# takes SIMPLE on steady schemes; pimpleNoLoopControl.C:50-70 reads moveMeshOuterCorrectors, simpleRho (default
# schemes().steady()), transportPredictionFirst and transportCorrectionFinal; fluidSolutionControl.C:47-49 reads
# models, thermophysics and flow; fluidSolver.C:63-65 reads correctPhi from pimple.dict(); findRefCell.C:43-46
# reads pRefCell / pRefPoint / pRefValue from the same dict. The writer copies each into SIMPLE
# (fv_solution.py FA-A24-1). Those rows are offered on a steady fluid case, with the mesh-motion rows v13 reads
# there too (AB1-C2): fluidSolver.C:69-73 checkMeshCourantNo, moving_fvMeshStitcher.C:1071 correctMeshPhi, both
# from the solution-control dict. The PIMPLE-loop-only rows (outerCorrectorResidualControl, algorithmMaxCo) hide.
STEADY_SIMPLE_ROWS = ('correctPhi', 'transportCorrectionFinal', 'transportPredictionFirst', 'simpleRho', 'flow',
                      'thermophysics', 'models', 'pressureReferenceMode', 'referencePressureValue',
                      'pressureReferenceCell', 'moveMeshOuterCorrectors', 'correctMeshPhi', 'checkMeshCourantNo')
_offered_before_ff0771 = offered


def steady_simple_case(f) -> bool:
    """A fluid case whose algorithm block is SIMPLE (FF-0771)."""
    return not f['pimple'] and not f['structural']


def offered(db, f=None, v=None) -> dict:  # noqa: F811 -- FF-0771: the SIMPLE rows of a steady fluid case
    f = f or facts(db)
    v = v if v is not None else read(db, f)
    o = _offered_before_ff0771(db, f, v)
    if steady_simple_case(f):
        for name in STEADY_SIMPLE_ROWS:
            o[name] = [True, True]
        for _axis, control in REFERENCE_AXES:
            o[control] = [True, v['pressureReferenceMode'] == 'point']
        # Q4 (owner decision 2026-12-02), exception (a): a Scheme Override `ddt default localEuler` makes the
        # case local time stepping (lts_on); schemes().steady() is then false, v13 reads PIMPLE
        # (singleRegionSolutionControl.C:55-63), the writer emits PIMPLE with its LTS controls
        # (fv_solution_writers.simple_block_allowed) and setRDeltaT reads maxDeltaT / minDeltaT
        # (incompressibleFluid/setRDeltaT.C:58-70), so their rows are offered.
        if lts_on(db, v['discretizationSchemeTime'], f['transient']):
            o['algorithmMaxDeltaT'] = [True, True]
            o['algorithmMinDeltaT'] = [True, True]
        # Exception (b): residualControl is read under SIMPLE too (singleRegionConvergenceControl.C:38-60) and
        # the film writer puts it in the steady film region's SIMPLE block (fv_solution.py GAP-V01-3).
        if f['film']:
            o['filmResidualControl'] = [True, True]
    return o


offered.__wrapped__ = _offered_before_ff0771


# ---- MRMP / FF-0841 (lane C): the page's multiphase block is ONE region's ---------------------------------
# v13 reads the alpha controls and the region PIMPLE from system/<region>/fvSolution, so the multiphase numerics
# live in regions/region/multiphase/numerics (RegionDB.multiphaseNumericsXPath). The page (and numerics.page.*)
# edits one multiphase region at a time: set_mp_region(rname) picks it; None = the first region running a
# multiphase model (found by its model, never by position), else the first region ('' single-region). The
# facts above that the multiphase rows hang on (multiphase, solver_family, euler, vof, correctors) are judged
# for that region. Appended so no cited line moves.
import contextvars as _contextvars  # noqa: E402

_MP_REGION = _contextvars.ContextVar('numerics_mp_region', default=None)


def set_mp_region(rname):
    """Pick the region whose multiphase block the page reads and writes (None = the default). Returns the
    token for reset_mp_region."""
    return _MP_REGION.set(rname)


def reset_mp_region(token):
    _MP_REGION.reset(token)


def mp_region(db=None) -> str:
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    db = db if db is not None else coredb.CoreDB()
    regions = db.getRegions()
    chosen = _MP_REGION.get()
    if chosen is not None and chosen in regions:
        return chosen
    mp = RegionDB.multiphaseRegions(db)
    return mp[0] if mp else (regions[0] if regions else '')


def mp_regions(db=None) -> list:
    """The regions the page's region selector lists: the regions running a multiphase model."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.multiphaseRegions(db if db is not None else coredb.CoreDB())


def _mpn() -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.multiphaseNumericsXPath(mp_region())


def _mp_solver_region(db):
    """findSolver's argument for the page's multiphase region: None (the case command) in a single-region case."""
    return mp_region(db) if len(db.getRegions()) > 1 else None


# AB1-D1 (2026-12-04): a structural (solidDisplacement) case reads the frozen-stage switches of its PIMPLE dict.
# foamRun.C:136-186 runs every module's outer loop through solver.pimple (solver.H:108, a pimpleNoLoopControl that
# derives fluidSolutionControl): `flow` gates moveMesh/motionCorrector and pressureCorrector, which is the D solve
# of solidDisplacement.C:178-237; `models` gates fvModels().correct(); `thermophysics` gates thermophysicalPredictor,
# which solidDisplacement.C:169-175 runs only with thermalStress (solid::thermophysicalPredictor, the e equation).
# fluidSolutionControl.C:47-49 reads the three (default true). Offered on a structural case: flow and models always,
# thermophysics with thermal stress on. Read but without effect, so not offered:
# - transportPredictionFirst gates thermophysicalTransportPredictor = thermophysicalTransport->predict()
#   (solid.C:159-162); isotropic.C:124-127 only calls the base no-op (solidThermophysicalTransportModel.C:144-145)
#   and anisotropic.C:458-468 only rebuilds its cached zone face lists;
# - transportCorrectionFinal gates thermophysicalTransportCorrector (solidDisplacement.C:240-246) =
#   thermophysicalTransport->correct(), a no-op for every solid model (solidThermophysicalTransportModel.C:148-149);
# - moveMeshOuterCorrectors (solid.C:132) matters only from the second outer corrector, and a structural case writes
#   no nOuterCorrectors (the LOOP rows are not offered on it), so pimple.firstIter() is always true.
STRUCTURAL_ROWS = ('flow', 'models')
STRUCTURAL_THERMAL_STRESS_ROWS = ('thermophysics',)
_offered_before_ab1_d1 = offered


def structural_thermal_stress(db=None) -> bool:
    """The structural model's thermal stress switch (constant/physicalProperties thermalStress)."""
    try:
        from foamflow.coredb.structural_db import StructuralDB
        return bool(StructuralDB.isThermalStressEnabled())
    except Exception:                                    # noqa: BLE001 - nothing stored: v13's default off
        return False


def offered(db, f=None, v=None) -> dict:  # noqa: F811 -- AB1-D1: the switches a structural case reads
    f = f or facts(db)
    v = v if v is not None else read(db, f)
    o = _offered_before_ab1_d1(db, f, v)
    if f['structural']:
        for name in STRUCTURAL_ROWS:
            o[name] = [True, True]
        thermal = structural_thermal_stress(db)
        for name in STRUCTURAL_THERMAL_STRESS_ROWS:
            o[name] = [thermal, True]       # AB1.FXQ: a hidden row stays enabled, as the page shows it
    return o


offered.__wrapped__ = _offered_before_ab1_d1


# ---- FF-0769: structural regions of a multi-region case ---------------------------------------------------------
# The page's structural rows read the case block (/numericalConditions/structuralSolid) and stay a single-region
# matter: in a multi-region case f['structural'] is False (is_structural_solid() asks the case command) and each
# structural region's own controls go through numerics.structural_region.get / .set (structural_region_ops.py),
# which reads the region's thermal stress here. facts() also lists the structural regions, so the page can offer
# them in its region selector. Appended so no register-cited line moves.
_structural_thermal_stress_case = structural_thermal_stress


def structural_thermal_stress(db=None, rname=None) -> bool:  # noqa: F811 - FF-0769: the region form
    """Thermal stress of the case (rname None or a single-region case) or of structural region ``rname``."""
    if rname is None:
        return _structural_thermal_stress_case(db)
    try:
        from foamflow.coredb.structural_db import StructuralDB
        return bool(StructuralDB.isThermalStressEnabled(rname, db))
    except Exception:                                    # noqa: BLE001 - nothing stored: v13's default off
        return False


structural_thermal_stress.__wrapped__ = _structural_thermal_stress_case
_facts_before_ff0769 = facts


def facts(db) -> dict:  # noqa: F811 - FF-0769: the structural regions
    f = _facts_before_ff0769(db)
    try:
        from foamflow.coredb.structural_db import StructuralDB
        f['structural_regions'] = list(StructuralDB.structuralRegions(db))
    except Exception:                                    # noqa: BLE001 - no store: none
        f['structural_regions'] = []
    return f


facts.__wrapped__ = _facts_before_ff0769


# ---- Owner decision 2026-12-09: the Moving Mesh rows follow GW.6 (supersedes AB1-C2 / FF-0771 for these rows) ----
# v13 reads moveMeshOuterCorrectors (pimpleNoLoopControl.C:50-54) and checkMeshCourantNo (fluidSolver.C:69-73) on
# any case, and correctMeshPhi from the solution-control dict (moving_fvMeshStitcher.C:1068-1072), but they act only
# when the mesh moves: meshCourantNo() sums mesh.phi() (fluidSolver.C:78-85), the modules' moveMesh.C reads
# moveMeshOuterCorrectors, and the stitcher's mesh-phi correction runs on a moving mesh only. The page shows its
# Moving Mesh group only when a region has mesh motion (GW.6 lane A, ffbf5355); numerics.page.get now offers the
# three rows only then too (the STEADY_SIMPLE_ROWS / scg offers above stand for a moving mesh), and an edit to one of
# them on a static mesh is answered not_applicable as any other row the page does not offer, with the reason and
# what makes it offered (conditions_ops._not_offered). Values already stored are still written by the case writer
# (fv_solution.py: the tri-state loop and _with_s_final_push_controls read the store, not this rule).
# GW.6 also hides the Pressure Reference row of the mode not chosen (_gw6ApplyReferenceMode): the location row
# (referencePressureLocationX/Y/Z) outside Point mode, the cell row in Point mode; offered follows (enabled kept).
# Appended so no register-cited line moves.
MOVING_MESH_ROWS = ('moveMeshOuterCorrectors', 'correctMeshPhi', 'checkMeshCourantNo')
MOVING_MESH_REASON = ('the mesh does not move, and v13 uses this control only on a moving mesh; it is offered '
                      'when a region has mesh motion (Setup > Dynamic Mesh)')


def mesh_moves(db=None) -> bool:
    """Does any region have mesh motion? The page's Moving Mesh gate (_gw6MeshMoves). Unknown: True (offered)."""
    try:
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        if db is None:
            from foamflow.coredb import coredb
            db = coredb.CoreDB()
        regions = list(db.getRegions() or ['']) or ['']
        service = DynamicMeshService()
        return any(service.hasMotionForRegion(r) for r in regions)
    except Exception:                                    # noqa: BLE001 - nothing readable: the rows stay offered
        import logging
        logging.getLogger(__name__).debug('mesh-motion probe failed; Moving Mesh rows kept', exc_info=True)
        return True


_facts_before_moving_mesh = facts


def facts(db) -> dict:  # noqa: F811 - owner 2026-12-09: the Moving Mesh gate
    f = _facts_before_moving_mesh(db)
    f['mesh_moves'] = mesh_moves(db)
    return f


facts.__wrapped__ = _facts_before_moving_mesh
_offered_before_moving_mesh = offered


def offered(db, f=None, v=None) -> dict:  # noqa: F811 - owner 2026-12-09: Moving Mesh rows; GW.6 reference rows
    f = f or facts(db)
    v = v if v is not None else read(db, f)
    o = _offered_before_moving_mesh(db, f, v)
    if not (f['mesh_moves'] if 'mesh_moves' in f else mesh_moves(db)):
        for name in MOVING_MESH_ROWS:
            o[name] = [False, o[name][1]]
    point = v['pressureReferenceMode'] == 'point'
    for _axis, control in REFERENCE_AXES:
        o[control] = [o[control][0] and point, o[control][1]]
    o['pressureReferenceCell'] = [o['pressureReferenceCell'][0] and not point, o['pressureReferenceCell'][1]]
    return o


offered.__wrapped__ = _offered_before_moving_mesh


# ---- GW.7 PF-5 / PF-1 (2026-12-11) ---------------------------------------------------------------------------------
# PF-5 alphaApplyPrevCorr (regions/region/multiphase/numerics, optional, absent = off): shown for the modules on
# twoPhaseSolver, which read it (twoPhaseSolver.C:65-66, default false), and enabled with semi-implicit MULES, the
# only variant that applies it (alphaPredictor.C:134, 167, 293).
# PF-1 maxParticleVolumeFraction (solutionControls, optional, blank = 0.99): the mandatory `max` of the dense
# carrier (incompressibleDenseParticleFluid.C:188-191), shown only for a dense particle case. v13 takes the smallest
# carrier volume fraction as 1 - max, so a value outside 0 to 1 is refused.
# Appended so no register-cited line moves.
PREVIOUS_CORRECTION = 'alphaApplyPrevCorr'
PREVIOUS_CORRECTION_MODULES = ('incompressibleVoF', 'compressibleVoF', 'incompressibleDriftFlux')
PREVIOUS_CORRECTION_REASON = ('OpenFOAM v13 applies the previous correction only with semi-implicit MULES; choose '
                              'Semi-Implicit MULES to enable it')
DENSE_MODULES = ('incompressibleDenseParticleFluid', 'compressibleDenseParticleFluid')
PARTICLE_FRACTION = 'maxParticleVolumeFraction'
PARTICLE_FRACTION_TITLE = 'Maximum Particle Volume Fraction'
PARTICLE_FRACTION_TEXT = ('Enter a volume fraction from 0 to 1, or leave blank for 0.99. The carrier fraction is kept '
                          'at or above 1 minus this value.')

_facts_before_pf1 = facts


def facts(db) -> dict:  # noqa: F811 - PF-1: the dense particle case
    import foamflow.openfoam.solver as solver
    f = _facts_before_pf1(db)
    try:
        f['dense'] = getattr(solver.findSolver(), 'solver_module', '') in DENSE_MODULES
    except Exception as error:  # noqa: BLE001 - FF-H1216: no solver resolves yet is quiet; any other fault is reported
        _probe_failed(error, 'the solver module (dense particle case)', absent=(solver.SolverNotFound,))
        f['dense'] = False
    return f


facts.__wrapped__ = _facts_before_pf1
_read_before_pf5 = read


def read(db, f=None) -> dict:  # noqa: F811 - PF-5: the previous-correction switch
    v = _read_before_pf5(db, f)
    v[PREVIOUS_CORRECTION] = str(_get(db, f'{_mpn()}/{PREVIOUS_CORRECTION}', 'false')).strip().lower() == 'true'
    return v


read.__wrapped__ = _read_before_pf5
_offered_before_pf1 = offered


def offered(db, f=None, v=None) -> dict:  # noqa: F811 - PF-1 / PF-5
    f = f or facts(db)
    v = v if v is not None else read(db, f)
    o = _offered_before_pf1(db, f, v)
    o[PREVIOUS_CORRECTION] = [o['mulesSemiImplicit'][0] and f['solver_family'] in PREVIOUS_CORRECTION_MODULES,
                              bool(v['mulesSemiImplicit'])]
    o[PARTICLE_FRACTION] = [bool(f.get('dense')), True]
    return o


offered.__wrapped__ = _offered_before_pf1
_defaults_before_pf5 = defaults


def defaults(f=None) -> dict:  # noqa: F811 - PF-5: off, v13's default
    d = _defaults_before_pf5(f)
    d[PREVIOUS_CORRECTION] = False
    return d


defaults.__wrapped__ = _defaults_before_pf5
_mules_items_before_pf5 = mules_items


def mules_items(db, v, ctx, items, messages):  # noqa: F811 - PF-5: kept while MULES is explicit, written only with it
    _mules_items_before_pf5(db, v, ctx, items, messages)
    _mules_put(db, items, PREVIOUS_CORRECTION, 'true' if v[PREVIOUS_CORRECTION] else 'false',
               'Apply Previous Correction')


mules_items.__wrapped__ = _mules_items_before_pf5


def particle_fraction_error(text) -> str:
    """Why a maximum particle volume fraction is refused; '' for a fraction from 0 to 1 or a blank."""
    text = str(text).strip()
    try:
        return '' if not text or 0.0 <= float(text) <= 1.0 else PARTICLE_FRACTION_TEXT
    except ValueError:
        return PARTICLE_FRACTION_TEXT


_save_plan_before_pf1 = save_plan


def save_plan(db, v, ctx) -> dict:  # noqa: F811 - PF-1: the fraction's range
    error = particle_fraction_error(v[PARTICLE_FRACTION])
    if error:
        return {'items': [], 'messages': [_message(PARTICLE_FRACTION_TITLE, error, True)], 'refused': True}
    return _save_plan_before_pf1(db, v, ctx)


save_plan.__wrapped__ = _save_plan_before_pf1


# ---- GW.7 PF-26 (2026-12-11) ---------------------------------------------------------------------------------------
# underRelaxationFactors/radiation (optional, blank = not written): the equation relaxation of the fvDOM rays,
# relaxationFactors.equations "ILambda.*" (radiativeIntensityRay.C:35 names them ILambda_*, :270 IiEq.relax()). v13
# has no default: without the entry the equation is not relaxed (fvMatrix.C relaxationFactor gives 1 or the
# `default` entry). Shown for fvDOM only: P1 solves G with no relax() call (P1.C:235-241), so a factor for G would
# do nothing.
RADIATION_FACTOR = 'underRelaxationFactorRadiation'
RADIATION_FACTOR_TITLE = 'Under-Relaxation Factor Radiation Intensity'
RADIATION_FACTOR_TEXT = 'Enter a factor from 0 to 1, or leave blank for no relaxation of the radiation intensity.'
_read_before_pf26 = read


def read(db, f=None) -> dict:  # noqa: F811 - PF-26
    v = _read_before_pf26(db, f)
    v[RADIATION_FACTOR] = (_get(db, NC + '/underRelaxationFactors/radiation', '') or '').strip()
    return v


read.__wrapped__ = _read_before_pf26
_offered_before_pf26 = offered


def offered(db, f=None, v=None) -> dict:  # noqa: F811 - PF-26
    f = f or facts(db)
    o = _offered_before_pf26(db, f, v)
    o[RADIATION_FACTOR] = [bool(f['fvdom']), True]
    return o


offered.__wrapped__ = _offered_before_pf26
_defaults_before_pf26 = defaults


def defaults(f=None) -> dict:  # noqa: F811 - PF-26: blank, v13 states none
    d = _defaults_before_pf26(f)
    d[RADIATION_FACTOR] = ''
    return d


defaults.__wrapped__ = _defaults_before_pf26


def radiation_factor_error(text) -> str:
    """Why a radiation intensity factor is refused; '' for a factor from 0 to 1 or a blank."""
    text = str(text).strip()
    try:
        return '' if not text or 0.0 <= float(text) <= 1.0 else RADIATION_FACTOR_TEXT
    except ValueError:
        return RADIATION_FACTOR_TEXT


_extras_items_before_pf26 = extras_items


def extras_items(db, v, items, messages):  # noqa: F811 - PF-26
    _extras_items_before_pf26(db, v, items, messages)
    _extras_put(db, items, 'underRelaxationFactors/', 'radiation', str(v[RADIATION_FACTOR]).strip(),
                RADIATION_FACTOR_TITLE)


extras_items.__wrapped__ = _extras_items_before_pf26
_save_plan_before_pf26 = save_plan


def save_plan(db, v, ctx) -> dict:  # noqa: F811 - PF-26: the factor's range
    error = radiation_factor_error(v[RADIATION_FACTOR])
    if error:
        return {'items': [], 'messages': [_message(RADIATION_FACTOR_TITLE, error, True)], 'refused': True}
    return _save_plan_before_pf26(db, v, ctx)


save_plan.__wrapped__ = _save_plan_before_pf26


# FF-1114c (R11.14 lane C, 2026-12-15): the run stop of a solidDisplacement case, PIMPLE residualControl D (the run
# ends once D's initial residual is below it: pimpleSingleRegionControl.C:106-113, convergenceControl.C:109-129).
# v13 has no default (no entry = no run stop on D): empty writes none. Not the per-step Corrector Tolerance
# (PIMPLE D, solidDisplacement.C:59). Appended so no cited line above moves: page value displacementResidual,
# leaf /numericalConditions/convergenceCriteria/D, offered only where the structural rows are (st).
DISPLACEMENT_RESIDUAL = 'displacementResidual'
DISPLACEMENT_RESIDUAL_LABEL = 'Displacement (D) run stop'
LINES = LINES + (DISPLACEMENT_RESIDUAL,)
KEYS = LINES + COMBOS + CHECKS + GROUPS


def _nonzero_text(text) -> bool:
    try:
        return float(str(text or '').strip() or 0) != 0.0
    except ValueError:
        return False


_all_criteria_zero_before_ff1114c = _all_criteria_zero


def _all_criteria_zero(v) -> bool:  # noqa: F811 - FF-1114c: a structural case may state only D
    if _nonzero_text(v.get(DISPLACEMENT_RESIDUAL)):
        return False
    return _all_criteria_zero_before_ff1114c(v)


_all_criteria_zero.__wrapped__ = _all_criteria_zero_before_ff1114c
_read_before_ff1114c = read


def read(db, f=None) -> dict:  # noqa: F811 - FF-1114c
    v = _read_before_ff1114c(db, f)
    v[DISPLACEMENT_RESIDUAL] = (_get(db, NC + '/convergenceCriteria/D', '') or '').strip()
    if not v['convergenceCriteria'] and _nonzero_text(v[DISPLACEMENT_RESIDUAL]):
        v['convergenceCriteria'] = True
        ctx = context(db, f, v)
        refresh(v, ctx)
        _show_mules_variant(v, ctx)
    return v


read.__wrapped__ = _read_before_ff1114c
_offered_before_ff1114c = offered


def offered(db, f=None, v=None) -> dict:  # noqa: F811 - FF-1114c: solidDisplacement only
    f = f or facts(db)
    out = _offered_before_ff1114c(db, f, v)
    out[DISPLACEMENT_RESIDUAL] = [bool(f['structural']), True]
    return out


offered.__wrapped__ = _offered_before_ff1114c
_defaults_before_ff1114c = defaults


def defaults(f=None) -> dict:  # noqa: F811 - FF-1114c
    d = _defaults_before_ff1114c(f)
    d[DISPLACEMENT_RESIDUAL] = ''
    return d


defaults.__wrapped__ = _defaults_before_ff1114c


def displacement_items(db, v, items, messages):
    text = str(v.get(DISPLACEMENT_RESIDUAL) or '').strip() if v['convergenceCriteria'] else ''
    try:
        if text and (not math.isfinite(float(text)) or float(text) < 0):
            raise ValueError(text)
    except ValueError:
        messages.append(_message(DISPLACEMENT_RESIDUAL_LABEL,
                                 'Enter a number, 0 or more, or leave blank for no run stop on D.', False))
        return
    _extras_put(db, items, 'convergenceCriteria/', 'D', text, 'D')


_extras_items_before_ff1114c = extras_items


def extras_items(db, v, items, messages):  # noqa: F811 - FF-1114c
    _extras_items_before_ff1114c(db, v, items, messages)
    displacement_items(db, v, items, messages)


extras_items.__wrapped__ = _extras_items_before_ff1114c


# FF-1117b (R11.15 t1, D-MP): Use Momentum Predictor is stored only when it differs from the v13 default of the
# page's region module (multiphaseEuler false, multiphaseEuler.C:53; every other module true,
# fluidSolutionControl.C:51); absent, the page shows and the writer applies that default (NumericalDB tail).
def _momentum_predictor_default(db=None) -> bool:
    from foamflow.coredb.numerical_db import momentumPredictorDefault
    try:
        rname = mp_region(db)
    except Exception:  # noqa: BLE001 - no project loaded (Reset to Defaults outside a case): the case command
        rname = None
    return momentumPredictorDefault(rname)


def _momentum_predictor(db) -> bool:
    from foamflow.coredb.numerical_db import USE_MOMENTUM_PREDICTOR_XPATH
    if db.exists(USE_MOMENTUM_PREDICTOR_XPATH):
        return db.getValue(USE_MOMENTUM_PREDICTOR_XPATH) == 'true'
    return _momentum_predictor_default(db)


# ---- FF-1119a/b (R11.17 v1, owner YES 2026-12-16, relaxation option A). End of file: no line above moves. ---------
# A transient (PIMPLE) case keeps the factors the user states in numericalConditions/transientRelaxationFactors
# (NumericalDB tail): the page shows a factor that is not set as blank with "not set (v13: no relaxation)", Reset to
# Defaults blanks them, and the save stores a typed factor (0..1) and removes a blanked one. v13 relaxes only what
# fvSolution names (solution.C:142-143, :247-268). The steady (SIMPLE) block and its 0.3/0.7/0.9 defaults are kept
# and saved as before; a transient save leaves them alone, so switching the time mode carries no stale defaults.
URF_LEAVES = tuple(leaf for _c, leaf, _l in URF)
TRANSIENT_FACTOR_TITLE = 'Under-Relaxation Factor'
TRANSIENT_FACTOR_TEXT = ('Enter a factor from 0 to 1, or leave it blank: a transient case relaxes only the factors '
                         'it states (blank = not set, factor 1, no relaxation).')


def _is_transient(f=None) -> bool:
    if f is not None and 'transient' in f:
        return bool(f['transient'])
    try:
        from foamflow.coredb.general_db import GeneralDB
        return bool(GeneralDB.isTimeTransient())
    except Exception:  # noqa: BLE001 - no project open (Reset outside a case): the steady template values
        return False


def transient_factor_error(text) -> str:
    """Why a transient factor is refused; '' for a blank or a factor from 0 to 1."""
    text = str(text if text is not None else '').strip()
    try:
        return '' if not text or 0.0 <= float(text) <= 1.0 else TRANSIENT_FACTOR_TEXT
    except ValueError:
        return TRANSIENT_FACTOR_TEXT


_read_before_ff1119a = read


def read(db, f=None) -> dict:  # noqa: F811 - FF-1119a
    f = f or facts(db)
    v = _read_before_ff1119a(db, f)
    if _is_transient(f):
        from foamflow.coredb.numerical_db import transientRelaxationFactor
        for control, leaf, _label in URF:
            v[control] = transientRelaxationFactor(db, leaf)
    return v


read.__wrapped__ = _read_before_ff1119a
_defaults_before_ff1119a = defaults


def defaults(f=None) -> dict:  # noqa: F811 - FF-1119a: transient factors are not set by default
    d = _defaults_before_ff1119a(f)
    if _is_transient(f):
        for control, _leaf, _label in URF:
            d[control] = ''
    return d


defaults.__wrapped__ = _defaults_before_ff1119a
_save_plan_before_ff1119a = save_plan


def save_plan(db, v, ctx) -> dict:  # noqa: F811 - FF-1119a
    if not _is_transient():
        return _save_plan_before_ff1119a(db, v, ctx)
    from foamflow.coredb.numerical_db import TRANSIENT_RELAXATION_XPATH
    for control, _leaf, label in URF:
        error = transient_factor_error(v.get(control))
        if error:
            return {'items': [], 'messages': [_message(label, error, True)], 'refused': True}
    # the earlier checks run on the steady block as stored, so they write nothing there
    steady = dict(v)
    for control, leaf, _label in URF:
        steady[control] = _get(db, f'{NC}/underRelaxationFactors/{leaf}', '') or ''
    plan = _save_plan_before_ff1119a(db, steady, ctx)
    if plan.get('refused'):
        return plan
    steady_xpaths = {f'{NC}/underRelaxationFactors/{leaf}' for leaf in URF_LEAVES}
    plan['items'] = [item for item in plan['items'] if not (item[0] == 'append' and item[1] in steady_xpaths)]
    plan['messages'] = [m for m in plan['messages'] if m.get('title') != 'Relaxation Factor']
    for control, leaf, label in URF:
        text = str(v.get(control) if v.get(control) is not None else '').strip()
        xpath = f'{TRANSIENT_RELAXATION_XPATH}/{leaf}'
        if db.exists(xpath):
            plan['items'].append(('append', xpath, text, label) if text else ('remove', xpath, label))
        elif text:
            plan['items'].append(('optional', xpath, text, label, ('',)))
    for control, name in FIELD_FACTOR_CONTROLS:   # FF-0370's warning, on the factors the case uses
        try:
            text = str(v.get(control) or '').strip()
            zero = bool(text) and float(text) == 0.0
        except ValueError:
            zero = False
        if zero:
            plan['messages'].append(_message(
                'Relaxation Factor', f'Under-relaxation factor {name} is 0: the field is held at its previous '
                'iteration, so the solution does not change. Enter a factor above 0 to let it move.', False))
    return plan


save_plan.__wrapped__ = _save_plan_before_ff1119a
_queue_before_ff1119a = queue


def queue(writer, items):  # noqa: F811 - FF-1119a: ('remove', xpath, label) takes a blanked factor out
    rest = []
    for item in items:
        if item[0] == 'remove':
            if rest:
                _queue_before_ff1119a(writer, rest)
                rest = []
            writer.removeElement(item[1])
        else:
            rest.append(item)
    if rest:
        _queue_before_ff1119a(writer, rest)


queue.__wrapped__ = _queue_before_ff1119a


def transient_factor_texts():
    """{URF control: stated factor or ''} for a transient case (what the page shows), None for a steady case.
    The Numerical Conditions page reads this instead of opening the database itself (W4 API guard)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.numerical_db import transientRelaxationFactor
    if not _is_transient():
        return None
    db = coredb.CoreDB()
    return {control: transientRelaxationFactor(db, leaf) for control, leaf, _label in URF}


# 1.1.2 (demo fix): a case with no region yet (no mesh, or an import still loading) has no
# regions/region/multiphase, so the per-region multiphase numerics (FF-0841) have nowhere to go. The
# save wrote them anyway and failed ("numberOfAlphaSpreadIterations could not be written ...
# region[name=""]"), refusing the whole page. They are skipped until the region exists; every other
# item is written as before. Appended so no register-cited line moves.
import re as _re_mp  # noqa: E402

_REGION_MULTIPHASE = _re_mp.compile(r'^(/regions/region\[name="[^"]*"\]/multiphase)(/|$)')


def _missing_region_multiphase(xpath) -> bool:
    m = _REGION_MULTIPHASE.match(str(xpath or ''))
    if not m:
        return False
    from foamflow.coredb import coredb
    try:
        return not coredb.CoreDB().exists(m.group(1))
    except Exception:
        return False


_queue_before_region_check = queue


def queue(writer, items):  # noqa: F811
    """``queue`` without the items that target a region's multiphase block that does not exist yet."""
    return _queue_before_region_check(writer, [i for i in items if not (
        len(i) > 1 and isinstance(i[1], str) and _missing_region_multiphase(i[1]))])
