#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Registry of v13 fvModels that are authored as structured entries.

R2-fix5 GFVM (v13 source-gap scan, SMC-xxx). Each spec records, from the v13
source named in ``source``:

* ``type``      the run-time selection name written as ``type``;
* ``libs``      libraries the entry must load (tutorial practice);
* ``required``  keys the model reads with a plain ``lookup`` (a missing one is
                a fatal error in the solver). ``a|b`` means one of the two;
* ``optional``  keys read with ``lookupOrDefault`` / ``readIfPresent`` /
                ``found`` (the v13 default is applied when they are absent);
* ``code``      keys carried as ``#{ ... #}`` code blocks.

An entry authored in the "Additional v13 fvModels" editor is a mapping with
``kind`` (a key of ``SPECS``), an optional ``name`` (the dictionary key),
an optional ``region`` (write only into that region's constant/fvModels) and
the model's own keys. ``validate_entry`` reports problems; it never raises.
"""

LIB_EULER = '"libmultiphaseEulerFvModels.so"'
LIB_INTER_REGION = '"libinterRegionFvModels.so"'

# Keys every fvModel entry may carry (fvModel.C / fvCellSet / generatedCellZone).
BASE_KEYS = ('type', 'libs', 'cellZone', 'active', 'points', 'select')
# Keys consumed by the editor, never written.
EDITOR_KEYS = ('kind', 'name', 'region', 'enabled')

# generatedCellZone.C:98-157 -> zoneGenerators::* accepted as a `cellZone` dict.
# (src/meshTools/zoneGenerators: cell/containsPoints, volume/*, set, union,
# difference, intersection, invert, clear, remove, write.)
ZONE_GENERATOR_TYPES = (
    'containsPoints', 'sphere', 'box', 'cylinder', 'annulus', 'hemisphere',
    'truncatedCone', 'insideSurface', 'set', 'union', 'difference',
    'intersection', 'invert', 'clear', 'remove', 'write',
)


def _spec(type_, source, required=(), optional=(), libs=(), code=(), note=''):
    return {
        'type': type_, 'source': source, 'required': tuple(required),
        'optional': tuple(optional), 'libs': tuple(libs), 'code': tuple(code),
        'note': note,
    }


_HTC_MODELS = ('constant', 'function1', 'function2', 'variable')

SPECS = {
    # --- SMC-003 ---------------------------------------------------------
    'heatTransfer': _spec(
        'heatTransfer',
        'src/fvModels/interRegion/heatTransfer/heatTransfer.C:55-61; '
        'heatTransferAv/heatTransferAv.C:50-56; '
        'heatTransferCoefficientModel.C:95',
        required=('semiImplicit', 'Ta', 'Av|AoV', 'heatTransferCoefficientModel'),
        optional=('phase', 'T', 'cellZone', 'constantCoeffs', 'function1Coeffs',
                  'function2Coeffs', 'variableCoeffs', 'htc', 'htcFunc',
                  'U', 'UNbr', 'a', 'b', 'c', 'L', 'Pr'),
        libs=(LIB_INTER_REGION,)),
    # --- SMC-004 / 005 (VoF) ---------------------------------------------
    'VoFClouds': _spec(
        'VoFClouds',
        'applications/modules/compressibleVoF/fvModels/VoFClouds/VoFClouds.C:61-82',
        required=('phase', 'carrierPhase'), optional=('clouds',)),
    'VoFFilmTransfer': _spec(
        'VoFFilmTransfer',
        'applications/modules/isothermalFilm/fvModels/filmVoFTransfer/'
        'VoFFilmTransfer.C:62-88',
        required=('filmPatch', 'phase'),
        optional=('deltaFactorToFilm', 'alphaToFilm', 'transferRateCoeff'),
        libs=('"libfilmVoFTransfer.so"',)),
    # --- SMC-006 / 007 / 008 / 009 / 011 (multiphaseEuler) ----------------
    'KochFriedlanderSintering': _spec(
        'KochFriedlanderSintering',
        'applications/modules/multiphaseEuler/fvModels/KochFriedlanderSintering/'
        'KochFriedlanderSintering.C:54-65,82-88',
        required=('populationBalance', 'Cs', 'n', 'm', 'Ta'), optional=('dpMin',),
        libs=(LIB_EULER,)),
    'reactionDrivenPhaseChange': _spec(
        'reactionDrivenPhaseChange',
        'applications/modules/multiphaseEuler/fvModels/reactionDrivenPhaseChange/'
        'reactionDrivenPhaseChange.C:49-52; src/fvModels/general/phaseChange/'
        'phaseChange.C:43-45,97-125',
        required=('phases', 'energySemiImplicit', 'specie|species'),
        optional=('alphas', 'rhos', 'cellZone'), libs=(LIB_EULER,)),
    'homogeneousCondensation': _spec(
        'homogeneousCondensation',
        'applications/modules/multiphaseEuler/fvModels/homogeneousCondensation/'
        'homogeneousCondensation.C:46-53; phaseChange.C:43-45,79-90',
        required=('phases', 'specie', 'energySemiImplicit', 'pSat'),
        optional=('alphas', 'rhos', 'cellZone'), libs=(LIB_EULER,)),
    'homogeneousLiquidPhaseSeparation': _spec(
        'homogeneousLiquidPhaseSeparation',
        'applications/modules/multiphaseEuler/fvModels/'
        'homogeneousLiquidPhaseSeparation/homogeneousLiquidPhaseSeparation.C:52-70',
        required=('phases', 'specie', 'energySemiImplicit', 'solubility'),
        optional=('alphas', 'rhos', 'cellZone'), libs=(LIB_EULER,)),
    'interfaceTurbulenceDamping': _spec(
        'interfaceTurbulenceDamping',
        'applications/modules/multiphaseEuler/fvModels/interfaceTurbulenceDamping/'
        'interfaceTurbulenceDamping.C:188 and .H usage (delta is required)',
        required=('phase', 'delta'), libs=(LIB_EULER,)),
    # --- SMC-012 / 013 -----------------------------------------------------
    'solidificationMelting': _spec(
        'solidificationMelting',
        'src/fvModels/general/solidificationMelting/solidificationMelting.C:69-96',
        required=('cellZone', 'Tsol', 'L', 'thermoMode', 'rhoRef', 'beta'),
        optional=('Tliq', 'alpha1e', 'relax', 'CpRef', 'rho', 'T', 'Cp', 'U',
                  'phi', 'Cu', 'q', 'g'),
        note='CpRef is required when thermoMode is lookup (:89-92).'),
    'VoFSolidificationMelting': _spec(
        'VoFSolidificationMelting',
        'applications/modules/compressibleVoF/fvModels/VoFSolidificationMelting/'
        'VoFSolidificationMelting.C:73-75 and .H usage',
        required=('cellZone', 'alphaSolidT', 'L'),
        optional=('relax', 'Cu', 'q')),
    # --- SMC-014 .. SMC-019 (general) -------------------------------------
    'effectivenessHeatExchanger': _spec(
        'effectivenessHeatExchanger',
        'src/fvModels/general/effectivenessHeatExchanger/'
        'effectivenessHeatExchanger.C:57-79',
        required=('cellZone', 'secondaryMassFlowRate', 'secondaryInletT',
                  'primaryInletT', 'faceZone', 'effectiveness'),
        optional=('U', 'T', 'phi')),
    'viscousHeating': _spec(
        'viscousHeating', 'src/fvModels/general/viscousHeating/viscousHeating.C:55',
        optional=('phase', 'cellZone')),
    'buoyancyEnergy': _spec(
        'buoyancyEnergy', 'src/fvModels/general/buoyancyEnergy/buoyancyEnergy.C:53-60',
        optional=('phase', 'U', 'cellZone')),
    # --- MA-073: verticalDamping.H:60-75 (forcing base: forcing.C:47-103) ---
    'verticalDamping': _spec(
        'verticalDamping', 'src/waves/fvModels/verticalDamping/verticalDamping.C:77; '
        'forcing/forcing.C:47-103',
        required=('lambda',), optional=('origin', 'direction', 'origins', 'directions',
                                        'scale', 'lambdaBoundary', 'writeForceFields', 'U'),
        libs=('"libwaves.so"',)),
    'acceleration': _spec(
        'acceleration', 'src/fvModels/general/acceleration/acceleration.C:54-66',
        required=('cellZone', 'velocity'),
        optional=('U', 'value', 'scale', 'values', 'type')),
    'radialActuationDisk': _spec(
        'radialActuationDisk',
        'src/fvModels/general/radialActuationDisk/radialActuationDisk.C:55; '
        'actuationDisk/actuationDisk.C:57-91',
        required=('cellZone', 'diskDir', 'Cp', 'Ct', 'diskArea', 'upstreamPoint',
                  'coeffs'),
        optional=('phase', 'U')),
    'propellerDisk': _spec(
        'propellerDisk', 'src/fvModels/propellerDisk/propellerDisk.C:50-81',
        required=('cellZone', 'normal', 'n', 'dPropeller', 'dHub', 'propellerCurve'),
        optional=('centre', 'phase', 'U', 'log'),
        libs=('"libpropellerDisk.so"',)),
    # --- SMC-020 / 021 / 022 ----------------------------------------------
    'coefficientMassTransfer': _spec(
        'coefficientMassTransfer',
        'src/fvModels/general/massTransfer/coefficientMassTransfer.C:43-46; '
        'massTransfer.C:62-85',
        required=('phases', 'C'), optional=('alphas', 'rhos', 'cellZone')),
    'coefficientPhaseChange': _spec(
        'coefficientPhaseChange',
        'src/fvModels/general/phaseChange/coefficientPhaseChange.C:43-48; '
        'phaseChange.C:43-45',
        required=('phases', 'energySemiImplicit', 'C'),
        optional=('specie', 'species', 'alphas', 'rhos', 'cellZone')),
    'zeroDimensionalMassSource': _spec(
        'zeroDimensionalMassSource',
        'src/fvModels/general/zeroDimensionalMassSource/zeroDimensionalMassSource.H '
        'usage', required=('massFlowRate',)),
    # --- SMC-023 / 024 / 025 ----------------------------------------------
    'sixDoFAcceleration': _spec(
        'sixDoFAcceleration',
        'src/fvModels/general/sixDoFAcceleration/sixDoFAcceleration.C:56,167',
        required=('accelerations',), optional=('U',),
        note='Needs a 6-DoF moving mesh (dynamicMeshDict).'),
    'rigidBodyPropellerDisk': _spec(
        'rigidBodyPropellerDisk',
        'src/fvModels/rigidBodyPropellerDisk/rigidBodyPropellerDisk.C:52-62; '
        'propellerDisk.C:50-81',
        required=('cellZone', 'body', 'centre', 'normal', 'n', 'dPropeller',
                  'dHub', 'propellerCurve'),
        optional=('phase', 'U', 'log'),
        libs=('"librigidBodyPropellerDisk.so"',),
        note='Needs rigidBodyMotion.'),
    'coded': _spec(
        'coded',
        'src/fvModels/general/codedFvModel/codedFvModel.H:162 TypeName("coded"); '
        'codedFvModel.C:67',
        required=('cellZone', 'field'),
        optional=('codeInclude', 'codeOptions', 'codeLibs', 'codeAddSup',
                  'codeAddRhoSup', 'codeAddAlphaRhoSup', 'name'),
        code=('codeInclude', 'codeOptions', 'codeLibs', 'codeAddSup',
              'codeAddRhoSup', 'codeAddAlphaRhoSup'),
        note='Runtime-compiled C++ (expert).'),
}

# FA-A28-6: kinds that look up another solver module's objects, so they can
# only be constructed in a region solved by that module (VoFClouds.C:65,
# VoFSolidificationMelting.C:83 compressibleTwoPhaseVoFMixture;
# VoFFilmTransfer.C:61 solvers::compressibleVoF; the multiphaseEuler fvModels
# look up its phaseSystem).
MODULE_KINDS = {
    'VoFClouds': 'compressibleVoF',
    'VoFSolidificationMelting': 'compressibleVoF',
    'VoFFilmTransfer': 'compressibleVoF',
    'KochFriedlanderSintering': 'multiphaseEuler',
    'reactionDrivenPhaseChange': 'multiphaseEuler',
    'homogeneousCondensation': 'multiphaseEuler',
    'homogeneousLiquidPhaseSeparation': 'multiphaseEuler',
    'interfaceTurbulenceDamping': 'multiphaseEuler',
}


def kinds_for_modules(modules):
    """The kinds a case whose regions run ``modules`` can construct."""
    return tuple(k for k in SPECS
                 if k not in MODULE_KINDS or MODULE_KINDS[k] in set(modules or ()))


NOT_A_MODEL = {
    'nucleation': (
        'applications/modules/multiphaseEuler/fvModels/nucleation/nucleation.C:34 '
        'defineTypeNameAndDebug only -- a mix-in interface with no '
        'addToRunTimeSelectionTable, so `type nucleation;` is not selectable.'),
}


def known_kinds():
    return tuple(SPECS)


def _has(entry, alternatives):
    return any(a in entry and entry[a] not in (None, '') for a in alternatives.split('|'))


def _zone_generator_problems(key, value):
    if isinstance(value, dict):
        gen = value.get('type')
        if gen not in ZONE_GENERATOR_TYPES:
            return [f"{key}: '{gen}' is not a v13 zoneGenerator "
                    f"({', '.join(ZONE_GENERATOR_TYPES)})"]
    return []


def validate_entry(entry):
    """Return a list of human-readable problems for one editor entry."""
    problems = []
    if not isinstance(entry, dict):
        return ['entry is not a mapping']
    kind = entry.get('kind')
    if kind in NOT_A_MODEL:
        return [f"'{kind}' is not a selectable fvModel: {NOT_A_MODEL[kind]}"]
    spec = SPECS.get(kind)
    if spec is None:
        return [f"unknown kind '{kind}' (known: {', '.join(SPECS)})"]
    for req in spec['required']:
        if not _has(entry, req):
            if '|' in req:
                problems.append(f"{kind}: one of {req.replace('|', ' / ')} is required")
            else:
                problems.append(f"{kind}: '{req}' is required")
    if kind == 'solidificationMelting' and entry.get('thermoMode') == 'lookup' \
            and not _has(entry, 'CpRef'):
        problems.append("solidificationMelting: 'CpRef' is required for thermoMode lookup")
    if kind == 'solidificationMelting' and entry.get('thermoMode') not in (
            None, '', 'thermo', 'lookup'):
        problems.append("solidificationMelting: thermoMode must be thermo or lookup")
    if kind == 'heatTransfer':
        model = entry.get('heatTransferCoefficientModel')
        if model not in (None, '') and model not in _HTC_MODELS:
            problems.append(f"heatTransfer: heatTransferCoefficientModel must be one of "
                            f"{', '.join(_HTC_MODELS)}")
    allowed = set(spec['required'] + spec['optional'] + BASE_KEYS + EDITOR_KEYS)
    allowed |= {a for r in spec['required'] for a in r.split('|')}
    for key in entry:
        if key not in allowed:
            problems.append(f"{kind}: unknown key '{key}' (not read by the v13 model)")
    if 'cellZone' in entry:
        problems.extend(_zone_generator_problems('cellZone', entry['cellZone']))
    return problems


def validate_models(entries, modules=None):
    """Validate a parsed list; returns ``[(index, problem), ...]``.
    With ``modules`` (the case's solver modules) a kind another module owns
    is a problem too (FA-A28-6)."""
    out = []
    if not isinstance(entries, list):
        return [(0, 'the value must be a YAML list of mappings')]
    for i, entry in enumerate(entries):
        for p in validate_entry(entry):
            out.append((i, p))
        kind = entry.get('kind') if isinstance(entry, dict) else None
        if modules is not None and kind in MODULE_KINDS and MODULE_KINDS[kind] not in set(modules):
            out.append((i, f"{kind} needs the {MODULE_KINDS[kind]} solver module"))
    for i, j, name in duplicate_names(entries):
        out.append((j, f'name "{name}" is already used by entry {i}; v13 keys fvModels '
                       'by name, so the later one would overwrite the first'))
    return out


def duplicate_names(entries):
    """AUD-028: ``[(first_index, later_index, name)]`` for entries that share a
    name in an overlapping region scope (no region means every region)."""
    seen, dups = [], []
    for j, e in enumerate(entries):
        if not isinstance(e, dict) or e.get('enabled') is False or e.get('kind') not in SPECS:
            continue
        name = e.get('name') or e['kind']
        reg = e.get('region') or ''
        hit = next((i for i, n, r in seen if n == name and (not r or not reg or r == reg)), None)
        if hit is not None:
            dups.append((hit, j, name))
        else:
            seen.append((j, name, reg))
    return dups


# --- SMC-030 : the wall-boiling stack ------------------------------------------
# wallBoiling.C:257-293 and the partitioning model constructors.
# FA-RC-6: the three KocamustafaogullariIshii classes all register the
# TypeName "KocamustafaogullariIshii" (e.g. KocamustafaogullariIshiiDepartureDiameter.H:93).
WALL_BOILING_SUBMODELS = {
    'partitioningModel': {
        'Lavieville': ('alphaCrit',),            # Lavieville.C:78
        'cosine': ('alphaLiquid0', 'alphaLiquid1'),   # cosine.C:86-87
        'linear': ('alphaLiquid0', 'alphaLiquid1'),   # linear.C:79-80
        'phaseFraction': (),
    },
    'nucleationSiteModel': {
        'KocamustafaogullariIshii': (), 'LemmertChawla': (),   # FA-RW1-1 TypeName, NucleationSite.H:90
    },
    'departureDiameterModel': {
        'KocamustafaogullariIshii': (), 'TolubinskiKostanchuk': (),   # DepartureDiameter.H:93
    },
    'departureFrequencyModel': {
        'Cole': (), 'KocamustafaogullariIshii': (),   # DepartureFrequency.H:89
    },
}
WALL_BOILING_OPTIONAL = ('tolerance', 'useLiquidTemperatureWallFunction', 'Prt',
                         'bubbleWaitingTimeRatio')   # wallBoiling.C:285-293
_WALL_BOILING_KINDS = ('wallBoiling', 'phaseSurfaceBoiling',
                       'heatTransferLimitedPhaseChange', 'raw')


def validate_wall_boiling_entry(entry):
    """Problems in one entry of the wallBoilingModels YAML stack."""
    if not isinstance(entry, dict):
        return ['entry is not a mapping']
    kind = entry.get('kind')
    if kind not in _WALL_BOILING_KINDS:
        return [f"unknown kind '{kind}' (expected one of {', '.join(_WALL_BOILING_KINDS)})"]
    problems = []
    if kind in ('wallBoiling', 'phaseSurfaceBoiling'):
        for sub, types in WALL_BOILING_SUBMODELS.items():
            block = entry.get(sub)
            if not isinstance(block, dict) or not block.get('type'):
                problems.append(f"{kind}: '{sub}' needs a mapping with a 'type'")
                continue
            t = block['type']
            if t not in types:
                problems.append(f"{kind}: {sub} type '{t}' is not one of "
                                f"{', '.join(types)}")
                continue
            for req in types[t]:
                if req not in block:
                    problems.append(f"{kind}: {sub} {t} requires '{req}'")
        if kind == 'phaseSurfaceBoiling' and not entry.get('phase'):
            problems.append("phaseSurfaceBoiling: 'phase' is required "
                            "(phaseSurfaceBoiling.C:261)")
    return problems


# MA-069 / 070 / 071: optional field / property NAME keys of structured models.
# Each is read with lookupOrDefault (the v13 default applies when absent), so
# they are written only when the author set them. Source per model:
FIELD_NAME_KEYS = {
    # porosityForce.C:55-61 (U, UNames); DarcyForchheimer.C:57-59 (rho, mu, nu)
    'porosityForce': ('U', 'UNames'),
    'porosityForce.DarcyForchheimer': ('U', 'UNames', 'rho', 'mu', 'nu'),
    # massSourceBase.C:46 (rho); volumeSource.C:50 (alpha) + fvModel phase
    'massSource': ('rho',),
    'volumeSource': ('phase', 'alpha'),
    # actuationDisk.C:57-64, buoyancyForce.C:52-60
    'actuationDisk': ('phase', 'U'),
    'buoyancyForce': ('phase', 'U'),
    # interRegionHeatTransfer.C:57-58, interRegionPorosityForce.C:56
    'interRegionHeatTransfer': ('T', 'TNbr'),
    'interRegionPorosityForce': ('U',),
}

_NAME_WORD = __import__('re').compile(r'^[A-Za-z_][A-Za-z0-9_.:]*$')
_NAME_LIST = __import__('re').compile(r'^\(\s*[A-Za-z_][A-Za-z0-9_.:]*(\s+[A-Za-z_][A-Za-z0-9_.:]*)*\s*\)$')


def parse_field_names(text, allowed):
    """Parse ``key=value`` entries (separated by ``;`` or newlines).

    Returns ``(ordered {key: value}, [problems])``. Keys outside ``allowed``
    and non-word values are reported and skipped; ``UNames`` takes a bracketed
    word list ``(U1 U2)``.
    """
    out, problems = {}, []
    for raw in str(text or '').replace('\n', ';').split(';'):
        item = raw.strip()
        if not item:
            continue
        sep = '=' if '=' in item else (':' if ':' in item else None)
        if sep is None:
            problems.append(f"'{item}' is not key=value")
            continue
        key, value = (s.strip() for s in item.split(sep, 1))
        if key not in allowed:
            problems.append(f"'{key}' is not read by this model (allowed: {', '.join(allowed)})")
        elif key == 'UNames' and _NAME_LIST.match(value):
            out[key] = value
        elif _NAME_WORD.match(value) and key != 'UNames':
            out[key] = value
        else:
            problems.append(f"'{key}' needs a field name" + (' list such as (U1 U2)' if key == 'UNames' else ''))
    return out, problems
