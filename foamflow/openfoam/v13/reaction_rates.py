# -*- coding: utf-8 -*-
"""GAP-V02-22, GAP-V02-25..27, GAP-V10-3: third-body, fall-off and non-equilibrium
reaction rates of an inline reaction row, with their coefficients.

OpenFOAM 13:
- src/thermophysicalModels/chemistryModel/reaction/makeReactions.C:66-118 registers
  {irreversible,reversible,nonEquilibriumReversible}ThirdBodyArrhenius and
  {irreversible,reversible}Arrhenius{Lindemann,Troe,SRI}FallOff.
- thirdBodyArrheniusReactionRateI.H:50-51: A/beta/Ta plus the third-body efficiencies in
  the reaction dictionary itself.
- thirdBodyEfficienciesI.H:59-78: ``coeffs`` (one (specie value) pair for EVERY specie,
  else fatal) or ``defaultEfficiency``.
- FallOffReactionRateI.H:59-62: subDicts k0, kInf, F, thirdBodyEfficiencies.
- LindemannFallOffFunctionI.H (reads nothing: F {}), TroeFallOffFunctionI.H:47-50
  (alpha Tsss Ts Tss), SRIFallOffFunctionI.H:49-53 (a b c d e).
- NonEquilibriumReversibleReaction.C:55-56: subDicts forward and reverse.
- tutorials/multicomponentFluid/counterFlowFlame2D_GRI/constant/reactionsGRI:3069-3180.

The row's A/beta/Ta columns are the forward rate (kInf, the high-pressure limit, for a
fall-off rate); the extra coefficients are stored per row as ``rate`` (key -> text).
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
def v13_type(reaction: str, rate: str) -> str:  # RX2-006: makeReaction.H:66-69, :87-90
    return reaction + rate[:1].upper() + rate[1:]  # ReactionType::typeName_() + ReactionRate::type().capitalise()

THIRD_BODY_TYPES = ('irreversibleThirdBodyArrhenius', 'reversibleThirdBodyArrhenius',
                    'nonEquilibriumReversibleThirdBodyArrhenius')
FALL_OFF_FUNCTIONS = ('Lindemann', 'Troe', 'SRI')
FALL_OFF_TYPES = tuple(f'{d}Arrhenius{f}FallOff'
                       for f in FALL_OFF_FUNCTIONS for d in ('irreversible', 'reversible'))
NEW_TYPES = ('nonEquilibriumReversibleThirdBodyArrhenius',) + FALL_OFF_TYPES

# GAP-V02-21/23/24/28/29/30/32: makeReactions.C:68 (LandauTeller, I/R/N), :74-76 (Janev,
# powerSeries, I/R), :124-152 (ChemicallyActivated x Lindemann/Troe/SRI, I/R), :171
# (LangmuirHinshelwood, I/R; gases and liquids).
LANDAU_TELLER_TYPES = tuple(f'{d}LandauTeller' for d in
                            ('irreversible', 'reversible', 'nonEquilibriumReversible'))
JANEV_TYPES = ('irreversibleJanev', 'reversibleJanev')
POWER_SERIES_TYPES = tuple(v13_type(d, 'powerSeries') for d in ('irreversible', 'reversible'))  # RX2-006
CHEM_ACTIVATED_TYPES = tuple(f'{d}Arrhenius{f}ChemicallyActivated'
                             for f in FALL_OFF_FUNCTIONS for d in ('irreversible', 'reversible'))
LANGMUIR_TYPES = ('irreversibleLangmuirHinshelwood', 'reversibleLangmuirHinshelwood')
# GAP-V02-31: makeReactions.C:168 forCoeffLiquids only. GAP-V02-33: makeReactions.C:175
# forCoeffGases only (makeGeneralReaction, IrreversibleReaction).
MICHAELIS_TYPE = 'irreversibleMichaelisMenten'
FLUX_LIMITED_TYPE = v13_type('irreversible', 'fluxLimitedLangmuirHinshelwood')  # RX2-006
NEW_TYPES = (NEW_TYPES + LANDAU_TELLER_TYPES + JANEV_TYPES + POWER_SERIES_TYPES
             + CHEM_ACTIVATED_TYPES + LANGMUIR_TYPES)
LIQUID_ONLY_TYPES = (MICHAELIS_TYPE,)
GAS_ONLY_TYPES = (FLUX_LIMITED_TYPE,)

F_KEYS = {'Lindemann': (), 'Troe': ('alpha', 'Tsss', 'Ts', 'Tss'), 'SRI': ('a', 'b', 'c', 'd', 'e')}
#: stored rate keys (CoreDB leaf names under the reaction element)
RATE_KEYS = ('k0A', 'k0beta', 'k0Ta', 'reverseA', 'reverseBeta', 'reverseTa',
             'Falpha', 'FTsss', 'FTs', 'FTss', 'Fa', 'Fb', 'Fc', 'Fd', 'Fe',
             'defaultEfficiency', 'efficiencies',
             # GAP-V02-21/23/24/28-33: LandauTeller B C (+reverse), Janev b, powerSeries
             # coeffs, MichaelisMenten Vmax Km S, (flux-limited) LangmuirHinshelwood
             'LTB', 'LTC', 'reverseLTB', 'reverseLTC', 'Janevb', 'PScoeffs',
             'MMVmax', 'MMKm', 'MMS',
             'LHreactants', 'LHa', 'LHA', 'LHTa', 'LHbeta', 'LHm',
             'FLadditional', 'FLs', 'FLAv', 'FLW')

#: the keys that hold a list of numbers (count; 0 = any count) and the ones that hold words
LIST_KEYS = {'Janevb': 9, 'PScoeffs': 4, 'LHA': 0, 'LHTa': 0, 'LHbeta': 0, 'LHm': 0, 'FLs': 0, 'FLW': 0}
WORD_LIST_KEYS = ('LHreactants', 'FLadditional')
OPTIONAL_KEYS = ('LHa', 'LHbeta', 'LHm', 'FLadditional', 'FLs', 'FLAv', 'FLW')


def fall_off_function(rtype: str) -> str:
    for f in FALL_OFF_FUNCTIONS:
        if rtype.endswith(f'{f}FallOff') or rtype.endswith(f'{f}ChemicallyActivated'):
            return f
    return ''


def needs(rtype: str) -> dict:
    """Which coefficient groups a type reads."""
    f = fall_off_function(rtype)
    n = {
        'k0': bool(f),
        'reverse': rtype.startswith('nonEquilibriumReversible'),
        'F': F_KEYS.get(f, ()) if f else (),
        'efficiencies': bool(f) or 'ThirdBody' in rtype,
    }
    n['extra'] = extra_keys(rtype)
    n['reverse_extra'] = ('reverseLTB', 'reverseLTC') if (
        n['reverse'] and rtype.endswith('LandauTeller')) else ()
    return n


def extra_keys(rtype: str) -> tuple:
    """GAP-V02-21/23/24/28-33: the coefficient keys a type reads beyond k0/F/efficiencies."""
    if rtype.endswith('LandauTeller'):
        return ('LTB', 'LTC')
    if rtype.endswith('Janev'):
        return ('Janevb',)
    if rtype.endswith('PowerSeries'):  # RX2-006
        return ('PScoeffs',)
    if rtype == MICHAELIS_TYPE:
        return ('MMVmax', 'MMKm', 'MMS')
    if rtype in LANGMUIR_TYPES:
        return ('LHreactants', 'LHa', 'LHA', 'LHTa', 'LHbeta', 'LHm')
    if rtype == FLUX_LIMITED_TYPE:
        return ('FLadditional', 'LHa', 'LHA', 'LHTa', 'LHbeta', 'LHm', 'FLs', 'FLAv', 'FLW')
    return ()


def uses_table_rate(rtype: str) -> bool:
    """False for the types whose rate does not read the row's A / beta / Ta columns
    (MichaelisMenten, LangmuirHinshelwood and its flux-limited form)."""
    return not (rtype == MICHAELIS_TYPE or rtype in LANGMUIR_TYPES or rtype == FLUX_LIMITED_TYPE)


def _numlist(text):
    toks = str(text or '').replace(',', ' ').replace(';', ' ').replace('(', ' ').replace(')', ' ').split()
    return [float(t) for t in toks]


def _wordlist(text):
    return str(text or '').replace(',', ' ').replace(';', ' ').replace('(', ' ').replace(')', ' ').split()


def n_reactants(equation: str) -> int:
    """Number of terms on the left of '=' (specieCoeffs::setLRhs counts the lhs species)."""
    lhs = str(equation or '').replace('"', '').split('=')[0]
    return len([t for t in lhs.split('+') if t.strip()])


def parse_efficiencies(text: str) -> list:
    """'CH4 2, H2O 6' / 'CH4 2; H2O 6' / 'CH4 2 H2O 6' -> [('CH4', 2.0), ('H2O', 6.0)]."""
    toks = str(text or '').replace(',', ' ').replace(';', ' ').replace('(', ' ').replace(')', ' ').split()
    if len(toks) % 2:
        raise ValueError('efficiencies must be specie/value pairs')
    return [(toks[i], float(toks[i + 1])) for i in range(0, len(toks), 2)]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


def efficiencies_dict(rate: dict, species) -> dict:
    """thirdBodyEfficiencies body: coeffs over every specie (listed value, others the
    default), or defaultEfficiency alone when nothing is listed."""
    default = rate.get('defaultEfficiency')
    default = float(default) if str(default or '').strip() else 1.0
    listed = parse_efficiencies(rate.get('efficiencies', ''))
    if not listed:
        return {'defaultEfficiency': default}
    species = list(species or [])
    if not species:
        logger.warning('third-body efficiencies need the mixture species; writing defaultEfficiency only')
        return {'defaultEfficiency': default}
    given = dict(listed)
    return {'coeffs': [[s, given.get(s, default)] for s in species]}


def apply(entry: dict, row: dict, species=None) -> None:
    """Rewrite a written reaction entry (type, reaction, A, beta, Ta, ...) to the v13 form
    of its rate type, using the row's stored ``rate`` coefficients."""
    rtype = str(entry.get('type', ''))
    if _apply_extra(entry, row, rtype):
        return
    if rtype not in THIRD_BODY_TYPES and rtype not in FALL_OFF_TYPES and rtype not in CHEM_ACTIVATED_TYPES:
        return
    rate = row.get('rate') or {}
    n = needs(rtype)
    fwd = {'A': entry.pop('A', 0.0), 'beta': entry.pop('beta', 0.0), 'Ta': entry.pop('Ta', 0.0)}
    eff = efficiencies_dict(rate, species)
    tail = {k: entry.pop(k) for k in ('Tlow', 'Thigh') if k in entry}
    entry.pop('defaultEfficiency', None)
    if n['k0']:
        entry['k0'] = {'A': _num(rate.get('k0A', 0)), 'beta': _num(rate.get('k0beta', 0)),
                       'Ta': _num(rate.get('k0Ta', 0))}
        entry['kInf'] = fwd
        entry['F'] = {k: _num(rate.get('F' + k, '')) for k in n['F']}
        entry['thirdBodyEfficiencies'] = eff
    elif n['reverse']:
        entry['forward'] = dict(fwd, **eff)
        entry['reverse'] = dict({'A': _num(rate.get('reverseA', 0)), 'beta': _num(rate.get('reverseBeta', 0)),
                                 'Ta': _num(rate.get('reverseTa', 0))}, **eff)
    else:
        entry.update(fwd)
        entry.update(eff)
    entry.update(tail)


def problems(rtype: str, rate: dict, equation: str = '') -> str:
    """'' or the first problem of a row's coefficients."""
    n = needs(rtype)
    bad = _extra_problems(rtype, rate, equation)
    if bad:
        return bad
    keys = []
    if n['k0']:
        keys += ['k0A', 'k0beta', 'k0Ta']
    if n['reverse']:
        keys += ['reverseA', 'reverseBeta', 'reverseTa']
    keys += ['F' + k for k in n['F']]
    keys += list(n['reverse_extra'])
    keys += [k for k in n['extra'] if k in ('LTB', 'LTC', 'MMVmax', 'MMKm')]
    if n['efficiencies'] and str(rate.get('defaultEfficiency', '')).strip():
        keys.append('defaultEfficiency')
    for k in keys:
        try:
            float(rate.get(k, ''))
        except (TypeError, ValueError):
            return f'{k} "{rate.get(k, "")}" is not a number'
    if n['efficiencies']:
        try:
            parse_efficiencies(rate.get('efficiencies', ''))
        except ValueError:
            return 'third-body efficiencies must be specie/value pairs, e.g. "H2O 6, CO2 2"'
    return ''


def _apply_extra(entry: dict, row: dict, rtype: str) -> bool:
    """GAP-V02-21/23/24/31/32/33: LandauTeller, Janev, powerSeries, MichaelisMenten,
    (flux-limited) LangmuirHinshelwood entries. True when the type was handled here."""
    rate = row.get('rate') or {}
    if rtype not in (LANDAU_TELLER_TYPES + JANEV_TYPES + POWER_SERIES_TYPES + LANGMUIR_TYPES
                     + (MICHAELIS_TYPE, FLUX_LIMITED_TYPE)):
        return False
    tail = {k: entry.pop(k) for k in ('Tlow', 'Thigh') if k in entry}
    if rtype in LANDAU_TELLER_TYPES:
        # LandauTellerReactionRateI.H:60-69: beta A Ta (or Ea) B C
        fwd = {'A': entry.pop('A', 0.0), 'beta': entry.pop('beta', 0.0), 'Ta': entry.pop('Ta', 0.0),
               'B': _num(rate.get('LTB', 0)), 'C': _num(rate.get('LTC', 0))}
        if rtype.startswith('nonEquilibriumReversible'):
            entry['forward'] = fwd
            entry['reverse'] = {'A': _num(rate.get('reverseA', 0)), 'beta': _num(rate.get('reverseBeta', 0)),
                                'Ta': _num(rate.get('reverseTa', 0)),
                                'B': _num(rate.get('reverseLTB', 0)), 'C': _num(rate.get('reverseLTC', 0))}
        else:
            entry.update(fwd)
    elif rtype in JANEV_TYPES:
        # JanevReactionRateI.H:66-77: beta A Ta b (nine coefficients)
        entry['b'] = _numlist(rate.get('Janevb', ''))
    elif rtype in POWER_SERIES_TYPES:
        # powerSeriesReactionRateI.H:55-63: beta A coeffs (four coefficients); no Ta
        entry.pop('Ta', None)
        entry['coeffs'] = _numlist(rate.get('PScoeffs', ''))
    elif rtype == MICHAELIS_TYPE:
        # MichaelisMentenReactionRateI.H:56-62: Vmax Km S
        for k in ('A', 'beta', 'Ta'):
            entry.pop(k, None)
        entry.update({'Vmax': _num(rate.get('MMVmax', 0)), 'Km': _num(rate.get('MMKm', 0)),
                      'S': str(rate.get('MMS', '')).strip()})
    elif rtype in LANGMUIR_TYPES:
        # LangmuirHinshelwoodReactionRateI.H:42-70: reactants (a) A Ta (beta) (m)
        for k in ('A', 'beta', 'Ta'):
            entry.pop(k, None)
        entry['reactants'] = _wordlist(rate.get('LHreactants', ''))
        _lh_common(entry, rate)
    else:
        # fluxLimitedLangmuirHinshelwoodReactionRateI.H:51-150
        for k in ('A', 'beta', 'Ta'):
            entry.pop(k, None)
        if _wordlist(rate.get('FLadditional', '')):
            entry['additionalAdsorbableSpecies'] = _wordlist(rate['FLadditional'])
        _lh_common(entry, rate)
        if str(rate.get('FLs', '')).strip():
            entry['s'] = _numlist(rate['FLs'])
            entry['Av'] = _num(str(rate.get('FLAv', '')).strip())
            entry['W'] = _numlist(rate.get('FLW', ''))
    entry.update(tail)
    return True


def _lh_common(entry: dict, rate: dict) -> None:
    if str(rate.get('LHa', '')).strip():
        entry['a'] = _num(rate['LHa'])
    entry['A'] = _numlist(rate.get('LHA', ''))
    entry['Ta'] = _numlist(rate.get('LHTa', ''))
    for k, key in (('beta', 'LHbeta'), ('m', 'LHm')):
        if str(rate.get(key, '')).strip():
            entry[k] = _numlist(rate[key])


def _extra_problems(rtype: str, rate: dict, equation: str = '') -> str:
    """The list / word coefficients of the GAP-V02-21..33 types: counts as the source requires."""
    keys = extra_keys(rtype)
    if not keys:
        return ''
    nr = n_reactants(equation) if str(equation or '').strip() else 0
    sizes = {}
    for k in keys:
        txt = str(rate.get(k, ''))
        if k in WORD_LIST_KEYS:
            words = _wordlist(txt)
            if k == 'LHreactants' and len(words) != 2:
                return 'reactants must name two species (LangmuirHinshelwoodReactionRateI.H:57-58)'
            sizes[k] = len(words)
        elif k == 'MMS':
            if not txt.strip():
                return 'S (the substrate specie) is required'
        elif k == 'FLAv':
            if str(rate.get('FLs', '')).strip() and not txt.strip():
                return 'Av is required when s is given'
        elif k in LIST_KEYS:
            if not txt.strip():
                if k in OPTIONAL_KEYS and not (k == 'FLW' and str(rate.get('FLs', '')).strip()):
                    continue
                return f'{k} is required'
            try:
                vals = _numlist(txt)
            except ValueError:
                return f'{k} "{txt}" must be a list of numbers'
            want = LIST_KEYS[k]
            if want and len(vals) != want:
                return f'{k} needs {want} numbers, {len(vals)} given'
            sizes[k] = len(vals)
    if rtype in LANGMUIR_TYPES:
        for k in ('LHA', 'LHTa', 'LHbeta', 'LHm'):
            if k in sizes and sizes[k] != 3:
                return f'{k} needs 3 numbers (LangmuirHinshelwoodReactionRateI.H:32-49)'
    if rtype == FLUX_LIMITED_TYPE and str(equation or '').strip():
        want = 1 + nr + sizes.get('FLadditional', 0)
        for k in ('LHA', 'LHTa', 'LHbeta', 'LHm'):
            if k in sizes and sizes[k] != want:
                return f'{k} needs {want} numbers (1 + {nr} reactants + additional species)'
        for k in ('FLs', 'FLW'):
            if k in sizes and sizes[k] != nr:
                return f'{k} needs {nr} numbers (one per reactant)'
    return ''


# RX2-005/006: every type an inline row may carry, each name built by the v13 rule
# (v13_type); the base rows of the dialog's type combo (makeReactions.C:66, :70;
# multiphaseEuler reactions/phaseSurfaceArrheniusReactionRate, makephaseSurfaceArrheniusReactions.C:38)
# plus NEW_TYPES and the gas-only / liquid-only ones.
BASE_TYPES = (v13_type('irreversible', 'Arrhenius'), v13_type('reversible', 'Arrhenius'),
              v13_type('irreversible', 'thirdBodyArrhenius'), v13_type('reversible', 'thirdBodyArrhenius'),
              v13_type('irreversible', 'phaseSurfaceArrhenius'))
ALL_TYPES = tuple(dict.fromkeys(BASE_TYPES + NEW_TYPES + LIQUID_ONLY_TYPES + GAS_ONLY_TYPES))
#: the keys a stored reaction row holds (species_combustion_model_db.setReactionList / getReactionList)
ROW_KEYS = ('id', 'enabled', 'type', 'equation', 'A', 'beta', 'Ta', 'phase', 'Tlow', 'Thigh', 'rate')


def row_problem(row) -> str:
    """RX2-005: '' or the first reason an inline reaction row cannot be written
    as v13 reads it. Reaction.C:173 (Reaction::New) stops on an unknown type;
    FallOffReactionRateI.H:59-62 and NonEquilibriumReversibleReaction.C:55-56
    read their k0 / reverse sub-dictionaries with no default, so a missing
    coefficient is refused rather than written as 0; a key the row does not
    hold would be dropped without a word, so it is refused too."""
    if not isinstance(row, dict):
        return 'a reaction row must be an object'
    for key in row:
        if key not in ROW_KEYS:
            return f'unknown key "{key}" (a row holds {", ".join(ROW_KEYS)}; third-body efficiencies go under rate)'
    rate = row.get('rate') or {}
    if not isinstance(rate, dict):
        return 'rate must be an object of coefficient keys'
    for key in rate:
        if key not in RATE_KEYS:
            return f'unknown rate key "{key}" (one of {", ".join(RATE_KEYS)})'
    rtype = str(row.get('type') or 'irreversibleArrhenius')
    if rtype not in ALL_TYPES:
        return f'unknown reaction type "{rtype}" (OpenFOAM 13 builds {", ".join(ALL_TYPES)})'
    if uses_table_rate(rtype):
        for key in ('A', 'beta', 'Ta'):
            try:
                float(row.get(key, 0.0))
            except (TypeError, ValueError):
                return f'{key} "{row.get(key)}" is not a number'
    if needs(rtype)['k0'] and not all(str(rate.get(k, '')).strip() for k in ('k0A', 'k0beta', 'k0Ta')):
        return f'{rtype} reads the low-pressure limit k0 (A, beta, Ta) with no default: give rate.k0A, k0beta, k0Ta'
    if needs(rtype)['reverse'] and not all(str(rate.get(k, '')).strip()
                                           for k in ('reverseA', 'reverseBeta', 'reverseTa')):
        return f'{rtype} reads the reverse rate (A, beta, Ta) with no default: give rate.reverseA, reverseBeta, reverseTa'
    return problems(rtype, rate, str(row.get('equation') or ''))
