# -*- coding: utf-8 -*-
"""Species & Combustion (work package S1-2): the dialog
``foamflow/view/setup/models/species_combustion_dialog.py``, its presets
(``premixed_xi_presets.py``, which only fill the dialog's fields) and the
region rules of ``species_combustion_region.py``.

``models.species_combustion.get``             the workflow, the mixture choices,
                                              the species and the balancing specie
``models.species_combustion.check``           the refusal the OK would give and the
                                              Diagnostics tab's validation lines
``models.species_combustion.preview``         a generated file as the dialog's
                                              settings would make it (nothing saved)
``models.species_combustion.save``            the dialog's OK, in one transaction
``models.species_combustion.save_transport``  the part of the settings the preview
                                              stages: workflow, reactions file,
                                              transport and diffusivities
``models.species_combustion.import_thermo``   the thermo-file import: the plan, then
                                              (``create``) the new mixture

The settings are one ``values`` object (``VALUES_SCHEMA``); every part but
``workflow`` and ``mixture`` may be left out, and a part left out is not
written.
"""
from __future__ import annotations

import math

from ..errors import FieldError, NotFound, ValidationFailed

COMB_XPATH = '/models/combustionModels'
FSD_XPATH = COMB_XPATH + '/fsd'
#: (leaf, the name the refusal gives)
FSD_NUMBERS = (('Cv', 'Cv'), ('ftVarMin', 'ftVarMin'), ('relaxation/C', 'C'), ('relaxation/alpha', 'alpha'),
               ('omega0', 'omega0'), ('eta', 'eta'), ('sigmaExt', 'sigmaExt'), ('omegaMin', 'omegaMin'))
FSD_SEED = ('<fsd xmlns="https://foamflow.org"><Cv>0.5</Cv>'
            '<ftVarMin>1e-8</ftVarMin><semiImplicit>false</semiImplicit>'
            '<fuel>CH4</fuel><relaxation><C>1.0</C><alpha>1.0</alpha>'
            '</relaxation><omega0>1.0</omega0><eta>-1.0</eta>'
            '<sigmaExt>1e6</sigmaExt><omegaMin>1e-4</omegaMin></fsd>')
#: MOD-027: optional coefficients, blank = leaf absent (v13 default)
COMB_COEFFS = ('edc/Cgamma', 'edc/Ctau', 'edc/exp1', 'edc/exp2', 'edc/outerCorrect',
               'laminar/integrateReactionRate', 'laminar/maxIntegrationTime', 'laminar/outerCorrect')
#: FF-0042: leaves singleStepCombustion reads (a bool is written true / false)
SALVAGED = ('infinitelyFastChemistry/semiImplicit', 'diffusion/semiImplicit', 'diffusion/C', 'diffusion/oxidant')
#: the leaves of the combustion part written with setValue, in the OK's order
COMB_LEAVES = (('model', 'model'), ('Cmix', 'pasr/Cmix'), ('edcVersion', 'edc/version'), ('C1', 'edc/C1'),
               ('C2', 'edc/C2'))
FV_GROUPS = ('xiIgnition', 'zeroDimensionalFixedPressure', 'zeroDimensionalMassSource')
OWNING_WORKFLOWS = ('reactingMulticomponent', 'premixedXi', 'zoneCombustion')
REACTING = ('reactingMulticomponent', 'zoneCombustion')
PREVIEW_TARGETS = ('constant/physicalProperties', 'constant/thermophysicalTransport',
                   'constant/chemistryProperties')
OPENFOAM_DEFAULT_NOTE = ("# thermophysicalTransport will NOT be written.\n"
                         "# OpenFOAM will use its built-in default\n"
                         "# (unityLewisEddyDiffusivity).\n\n"
                         "# To generate an explicit dictionary, change\n"
                         "# 'Transport File Mode' to 'Write Explicit Dictionary'.")

_OBJ, _LIST, _TEXT, _BOOL, _NUM = dict, list, str, bool, (int, float)
#: part -> (type, nullable)
VALUES_SCHEMA = {
    'region': (_TEXT, True), 'workflow': (_TEXT, False), 'mixture': (_TEXT, True),
    'transport': (_OBJ, False), 'diffusivities': (_OBJ, False), 'boundaries': (_OBJ, False),
    'initial': (_OBJ, False), 'combustion': (_OBJ, False), 'chemistry': (_OBJ, False),
    'chemkin': (_OBJ, False), 'reactionList': (_LIST, False), 'reactionMechanism': (_OBJ, False),
    'singleReactionRate': (_OBJ, True), 'premixed': (_OBJ, False), 'ignitionSites': (_LIST, False),
    'mixtureType': (_TEXT, True), 'stoichiometricAFR': (_NUM, True), 'mixtureRoles': (_OBJ, False),
    'zone': (_OBJ, False), 'fvmodels': (_OBJ, False), 'reactionsFile': (_TEXT, False),
    'assignRegion': (_BOOL, False),
}
TRANSPORT_KEYS = {
    'enabled': (_BOOL, False), 'mixtureMaterial': (_TEXT, True), 'fieldNaming': (_TEXT, False),
    'defaultSpeciesCalculated': (_BOOL, False), 'compositionInputMode': (_TEXT, True),
    'diffusionModel': (_TEXT, True),
    'mixtureDiffusionCoefficients': (_BOOL, False), 'thermalDiffusion': (_BOOL, False),
    'thermophysicalTransportMode': (_TEXT, True), 'thermophysicalTransportModel': (_TEXT, True),
    'Prt': (_NUM, False), 'Sct': (_NUM, False),
}
DIFF_KEYS = {'kind': (_TEXT, True), 'D': (_OBJ, False), 'thermal': (_OBJ, False), 'DT': (_OBJ, True),
             'pairs': (_OBJ, False)}
COMBUSTION_KEYS = {'model': (_TEXT, True), 'Cmix': (_TEXT, False), 'edcVersion': (_TEXT, False),
                   'C1': (_TEXT, False), 'C2': (_TEXT, False), 'coefficients': (_OBJ, False),
                   'infinitelyFastChemistryC': (_TEXT, False), 'fsd': (_OBJ, True), 'salvaged': (_OBJ, False)}
ZONE_KEYS = {'cellZone': (_TEXT, False), 'model': (_TEXT, False)}
RATE_KEYS = ('A', 'beta', 'Ta')

_VALUES_DOC = ('the settings: {workflow, mixture (mid or null), region?, transport?, diffusivities? {kind Dm|D, D, '
               'thermal, DT, pairs}, boundaries? {bcid: {specie mid: text}}, initial? {specie mid: text}, '
               'combustion? {model, Cmix, edcVersion, C1, C2, coefficients {"edc/Cgamma": text, ...}, '
               'infinitelyFastChemistryC, fsd {leaf: text, fuel, semiImplicit} or null, salvaged {"diffusion/C": '
               'text, ...}}, chemistry? {enabled, solver, ..., cTauChem, tdac {initialSet, ..., one key per leaf of coredb/isat_controls.py}}, chemkin?, reactionList?, reactionMechanism?, singleReactionRate? {A, beta, '
               'Ta}, premixed?, ignitionSites?, mixtureType?, stoichiometricAFR?, mixtureRoles?, zone? {cellZone, '
               'model}, fvmodels? {xiIgnition|zeroDimensionalFixedPressure|zeroDimensionalMassSource: editor '
               'values}, reactionsFile?, assignRegion?}')


# ---------------------------------------------------------------------------- values
def _refuse(field, message, code=None, cause=None, **extra):
    if code is None:       # FF-0741: the published code; the family's word stays as the reason
        code, extra = 'schema_refused', {'reason': 'value_refused', **extra}
    raise ValidationFailed(message, errors=[FieldError(field, code, message, **extra)], cause=cause)


def _check_keys(obj, schema, where):
    for key, value in obj.items():
        if key not in schema:
            _refuse(f'{where}{key}', 'unknown key', 'unknown_field', reason='unknown_key')
        kind, nullable = schema[key]
        if value is None:
            if not nullable:
                _refuse(f'{where}{key}', 'a value is required', 'missing', reason='type_refused')
            continue
        if kind is _NUM and isinstance(value, bool) or not isinstance(value, kind):
            _refuse(f'{where}{key}', f'{getattr(kind, "__name__", "number")} required', 'wrong_type', reason='type_refused')


def check_values(values) -> dict:
    """The ``values`` object, refused where a part is unknown or of the wrong type."""
    if not isinstance(values, dict):
        _refuse('values', 'an object is required', 'wrong_type', reason='type_refused')
    for key in ('workflow', 'mixture'):
        if key not in values:
            _refuse(key, 'required', 'missing', reason='required')
    _check_keys(values, VALUES_SCHEMA, '')
    for part, schema in (('transport', TRANSPORT_KEYS), ('diffusivities', DIFF_KEYS),
                         ('combustion', COMBUSTION_KEYS), ('zone', ZONE_KEYS)):
        if values.get(part) is not None:
            _check_keys(values[part], schema, part + '.')
    for key in values.get('fvmodels') or {}:
        if key not in FV_GROUPS:
            _refuse(f'fvmodels.{key}', f'one of {", ".join(FV_GROUPS)}', 'unknown_field', reason='unknown_key')
    for key in (values.get('combustion') or {}).get('coefficients') or {}:
        if key not in COMB_COEFFS:
            _refuse(f'combustion.coefficients.{key}', f'one of {", ".join(COMB_COEFFS)}', 'unknown_field', reason='unknown_key')
    for key in (values.get('combustion') or {}).get('salvaged') or {}:
        if key not in SALVAGED:
            _refuse(f'combustion.salvaged.{key}', f'one of {", ".join(SALVAGED)}', 'unknown_field', reason='unknown_key')
    for key in values.get('singleReactionRate') or {}:
        if key not in RATE_KEYS:
            _refuse(f'singleReactionRate.{key}', 'one of A, beta, Ta', 'unknown_field', reason='unknown_key')
    return values


def _species(mixture) -> dict:
    from foamflow.coredb.material_db import MaterialDB
    return MaterialDB.getSpecies(mixture)


def _text(value) -> str:
    return '' if value is None else str(value)


def _number(value):
    """float of a text or a number (ValueError when it is not one)."""
    if isinstance(value, bool):
        raise ValueError(value)
    number = float(value)
    if not math.isfinite(number):       # FF-0868: nan / inf reached the dictionary as repr() text
        raise ValueError(value)
    return number


# ---------------------------------------------------------------------------- region rules
def _material(db, rname):
    from foamflow.coredb.region_db import RegionDB
    try:
        return RegionDB.getMaterial(rname) or ''
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


def _is_fluid(db, rname) -> bool:
    from foamflow.base.material.material import Phase
    from foamflow.coredb.material_db import MaterialDB
    mid = _material(db, rname)
    if not mid:
        return False
    try:
        return MaterialDB.getPhase(mid) != Phase.SOLID
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def _is_mixture(db, rname) -> bool:
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    try:
        return MaterialDB.getType(_material(db, rname)) == MaterialType.MIXTURE
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def resolve_region(requested=None) -> str:
    """AJ SC, P1-09: the region the dialog reads and writes -- a requested
    fluid region, else the first fluid region holding a mixture, else the first
    fluid region; only a case with no fluid region falls back to the first."""
    from foamflow.coredb import coredb
    try:
        db = coredb.CoreDB()
        regions = db.getRegions()
    except (LookupError, AssertionError, AttributeError):
        return ''
    if not regions:
        return ''
    if requested is not None and requested in regions and _is_fluid(db, requested):
        return requested
    fluids = [r for r in regions if _is_fluid(db, r)]
    for r in fluids:
        if _is_mixture(db, r):
            return r
    if fluids:
        return fluids[0]
    return regions[0]


def assignment_allowed(rname, mixture) -> bool:
    """P1-09: the store's half of the region assignment rule -- the region
    exists, its material is not already ``mixture`` and it is not solid."""
    from foamflow.coredb import coredb
    try:
        db = coredb.CoreDB()
        if rname not in db.getRegions():
            return False
    except (LookupError, AssertionError, AttributeError):
        return False
    current = _material(db, rname)
    if current == mixture:
        return False
    if current and not _is_fluid(db, rname):
        return False
    return True


# ---------------------------------------------------------------------------- refusals
def _fsd_error(fsd):
    """The first FSD field that is not a number (its name), 'fuel' when the
    fuel is blank, else None."""
    for leaf, label in FSD_NUMBERS:
        try:
            float(_text((fsd or {}).get(leaf)))
        except ValueError:
            return label
    if not _text((fsd or {}).get('fuel')).strip():
        return 'fuel'
    return None


def _uses_chemistry(model, child) -> bool:
    """reaction_mechanism.py `_consumerUsesChemistry`, for the unsaved choice."""
    from foamflow.openfoam.v13.combustion_registry import CombustionRegistry, effective_combustion_model
    if model in (None, 'none', 'off', 'premixed'):
        return False

    class _Unsaved:
        def getValue(self, _xpath):
            return child

    return CombustionRegistry.instance().uses_chemistry(effective_combustion_model(model, db=_Unsaved()))


def _single_rate_applies(values) -> bool:
    mech = values.get('reactionMechanism')
    if mech is None or mech.get('mode') != 'singleReaction':
        return False
    return _uses_chemistry((values.get('combustion') or {}).get('model'), (values.get('zone') or {}).get('model'))


def _single_rate_acceptable(rate) -> bool:
    try:
        a, beta, ta = (_number((rate or {}).get(k)) for k in RATE_KEYS)
    except (ValueError, TypeError):
        return False
    return a > 0 and all(math.isfinite(v) for v in (a, beta, ta))


def equation_species(equation: str) -> set:
    """Specie names of 'a + 2B^1.5 = C': specieCoeffs.C:39-67 reads an optional
    coefficient, then the name, cut at '^'."""
    import re
    names = set()
    for side in (equation or '').split('='):
        for term in side.split('+'):
            toks = term.split()
            if not toks:
                continue
            name = toks[-1].split('^', 1)[0]
            if len(toks) == 1:
                name = re.sub(r'^\d*\.?\d+(?:[eE][-+]?\d+)?(?=[A-Za-z])', '', name)
            if name:
                names.add(name)
    return names


def _unknown_reaction_species(values) -> list:
    """FA-A34-6: species of the emitted reactions that the mixture lacks."""
    mech = values.get('reactionMechanism') or {}
    if mech.get('mode') == 'singleReaction':
        equations = [mech.get('singleReactionEquation') or '']
    elif mech.get('mode') == 'reactionList':
        equations = [r.get('equation') or '' for r in values.get('reactionList') or [] if r.get('enabled')]
    else:
        return []
    mixture = values.get('mixture')
    names = set(_species(mixture).values()) if mixture else set()
    if not names:
        return []
    used = set().union(*(equation_species(e) for e in equations)) if equations else set()
    return sorted(used - names)


def refusal(values, db=None):
    """The first refusal of the dialog's OK, as {field, title, message}, or None."""
    from foamflow.coredb import coredb
    workflow = values.get('workflow')
    premixed = values.get('premixed') or {}
    if (workflow == 'premixedXi' and premixed.get('flameSpeedCorrelation') == 'RaviPetersen'
            and not _text(premixed.get('raviPetersenCoeffs')).strip()):
        return {'field': 'premixed.raviPetersenCoeffs', 'title': 'Premixed Xi Combustion',
                'message': 'The Ravi-Petersen flame speed correlation needs its coefficient table (TRef, pPoints, '
                           'EqRPoints, alpha, beta). Enter it, or choose another correlation.'}
    if workflow == 'premixedXi':
        mixture_type = values.get('mixtureType') or 'homogeneous'
        afr = values.get('stoichiometricAFR')
        if mixture_type != 'homogeneous' and (afr is None or afr <= 0):
            return {'field': 'stoichiometricAFR', 'title': 'Premixed Xi Combustion',
                    'message': f'The {mixture_type} mixture needs a positive Stoichiometric AFR. v13 reads '
                               f'stoichiometricAirFuelMassRatio for every mixture that is not homogeneous, and the '
                               f'case aborts at thermophysical construction without it. Enter the ratio, or choose '
                               f'the homogeneous mixture type.'}
    if workflow == 'zoneCombustion' and not _text((values.get('zone') or {}).get('cellZone')).strip():
        return {'field': 'zone.cellZone', 'title': 'Zone Combustion',
                'message': 'Zone combustion needs a target cell zone. Enter it, or choose the Reacting workflow.'}
    reacting = workflow in REACTING
    combustion = values.get('combustion') or {}
    if reacting and combustion.get('model') == 'fsd' and combustion.get('fsd') is not None:
        bad = _fsd_error(combustion['fsd'])
        if bad:
            return {'field': 'combustion.fsd', 'title': 'FSD Coefficients',
                    'message': f'The FSD coefficient {bad} must be a number (the fuel must be named). v13 reads '
                               f'every FSDCoeffs keyword with no default.'}
    if reacting and _single_rate_applies(values) and not _single_rate_acceptable(values.get('singleReactionRate')):
        return {'field': 'singleReactionRate', 'title': 'Single-Reaction Arrhenius Rate',
                'message': 'The selected combustion model integrates chemistry, so the single reaction needs an '
                           'Arrhenius rate: a positive A and numeric beta and Ta. Enter them, or choose a single-step '
                           'model or the inline reaction list.'}
    xi = (values.get('fvmodels') or {}).get('xiIgnition') or {}
    if xi.get('enabled') and xi.get('xiCorr/type') == 'planar':
        return {'field': 'fvmodels.xiIgnition.xiCorr/type', 'title': 'XiCorr Type',
                'message': 'The planar XiCorr cannot be built by OpenFOAM 13. Choose spherical or cylindrical.'}
    if reacting:
        unknown = _unknown_reaction_species(values)
        if unknown:
            return {'field': 'reactionMechanism', 'title': 'Reaction Species',
                    'message': 'These reaction species are not in the mixture: %s. Add them to the mixture or '
                               'correct the reactions.' % ', '.join(unknown)}
    tdac = (values.get('chemistry') or {}).get('tdac')
    if tdac is not None:
        from foamflow.openfoam.constant.chemistry_properties import tdacRefusal
        from foamflow.openfoam.constant.specie_extras import speciesWithoutElements
        text = tdacRefusal(tdac, missing_elements=_missing_elements(db or coredb.CoreDB(), values, speciesWithoutElements))  # RX2-007
        if text:
            return {'field': 'chemistry.tdac', 'title': 'Chemistry Reduction (DAC)', 'message': text}
    return _rx2_refusal(values, db or coredb.CoreDB())  # RX2-001/003/004/005/016


# ---------------------------------------------------------------------------- writes
def _transport_params(db, values) -> dict:
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    t = dict(values['transport'])
    mixture = values['mixture']
    params = {'enabled': t.pop('enabled', values['workflow'] != 'off'),
              'mixtureMaterial': t.pop('mixtureMaterial', mixture),
              'fieldNaming': t.pop('fieldNaming', 'Y.<species>'),
              # FF-0098: derived, not the display
              'defaultSpecies': SpeciesCombustionModelDB.balancingSpecieName(mixture, db)}
    params.update(t)
    return params


def _diffusivity_kind(values):
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    d = values.get('diffusivities') or {}
    if 'kind' in d:
        return d['kind']
    t = values.get('transport') or {}
    return SpeciesCombustionModelDB.diffusivityTableKind({
        'thermophysicalTransportModel': t.get('thermophysicalTransportModel'),
        'mixtureDiffusionCoefficients': bool(t.get('mixtureDiffusionCoefficients'))})


def _numbers(table, where) -> dict:
    out = {}
    for key, value in (table or {}).items():
        try:
            out[key] = _number(value)
        except (ValueError, TypeError) as exc:
            _refuse(f'{where}.{key}', f'a number is required, not {value!r}', cause=exc)
    return out


def _in_species_order(table, names):
    """``table`` keyed by specie name (or 'a-b' pair) in the mixture's specie
    order, as the dialog's tables list them (the stored element keeps the order
    it is given); a name the mixture lacks keeps its place after them."""
    rank = {name: i for i, name in enumerate(names)}
    late = len(names)

    def key(item):
        parts = item[0].split('-') if item[0] not in rank else [item[0]]
        return tuple(rank.get(p, late) for p in parts)

    return dict(sorted(table.items(), key=key))


def _write_diffusivities(db, values):
    """FF-0140: the table the writer reads -- Dm (per specie, with DT) or D
    (binary pairs; DT under Soret only)."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    d = values['diffusivities']
    kind = _diffusivity_kind(values)
    names = list(_species(values['mixture']).values()) if values.get('mixture') else []

    def table(key):
        return _in_species_order(_specie_keyed(_numbers(d.get(key), f'diffusivities.{key}'), values, key), names)  # RX2-010

    if kind == 'Dm':
        SCM.setSpeciesDiffusivities(table('D'), db=db)
        SCM.setThermalDiffusivities(table('thermal'), db=db)
    elif kind == 'D':
        if d.get('DT') is not None:
            SCM.setThermalDiffusivities(table('DT'), db=db)
        SCM.setBinaryPairDiffusivities(table('pairs'), db=db)


def _write_reactions_file(db, path):
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    path = (path or '').strip()
    if path:
        SCM.setExternalDataFile('reactions', path, db=db)
    else:
        SCM.removeExternalDataFile('reactions', db=db)


def _stage_transport(db, values):
    """The preview's staging (the dialog's `_persistCurrentSettings`)."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    SCM.setWorkflowType(values['workflow'], db=db)
    if 'reactionsFile' in values:
        _write_reactions_file(db, values['reactionsFile'])
    if values.get('transport') is not None:
        SCM.setSpeciesTransportParams(_transport_params(db, values), db=db)
    if values.get('diffusivities') is not None:
        _write_diffusivities(db, values)


def _write_composition(db, values, region):
    """FF-0004: the boundary and initial-value species tables, each address
    created when missing before it is written."""
    from foamflow.coredb.boundary_db import BoundaryDB, ensureSpecieComposition
    mixture = values['mixture']
    species = _species(mixture)
    mids = list(species.keys())
    known = {str(m) for m in mids}

    def rows(table, where):
        for smid, text in table.items():
            if str(smid) not in known:
                raise NotFound(f'{smid!r} is not a specie of the mixture {mixture!r}', field=f'{where}.{smid}',
                               choices=sorted(known))
            yield smid, text

    for bcid, table in (values.get('boundaries') or {}).items():
        xpath = BoundaryDB.getXPath(bcid)
        if not db.exists(xpath):
            raise NotFound(f'no boundary {bcid!r}', field=f'boundaries.{bcid}')
        ensureSpecieComposition(db, xpath, mixture, mids)
        for smid, text in rows(table or {}, f'boundaries.{bcid}'):
            db.setValue(f'{xpath}/species/mixture[mid="{mixture}"]/specie[mid="{smid}"]/value', _text(text))
    if 'initial' in values:
        xpath = f'/regions/region[name="{region}"]/initialization/initialValues'
        ensureSpecieComposition(db, xpath, mixture, mids)
        for smid, text in rows(values['initial'] or {}, 'initial'):
            db.setValue(f'{xpath}/species/mixture[mid="{mixture}"]/specie[mid="{smid}"]/value', _text(text))


def _write_optional_leaf(db, model, tag, value):
    """MOD-027: write a coefficient, creating its model element; blank removes it."""
    parent = f'{COMB_XPATH}/{model}'
    xp = f'{parent}/{tag}'
    if value:
        if db.exists(xp):
            db.setValue(xp, value)
        else:
            if not db.exists(parent):
                db.addElementFromString(COMB_XPATH, f'<{model} xmlns="https://foamflow.org"/>')
            from xml.sax.saxutils import escape     # FF-0868: the text is data, not markup
            db.addElementFromString(parent, f'<{tag} xmlns="https://foamflow.org">{escape(value)}</{tag}>')
    elif db.exists(xp):
        db.removeElement(xp)


def _write_fsd(db, fsd):
    """FF-0119: creates the optional `fsd` element, then every leaf the FSD writer reads."""
    if not db.exists(FSD_XPATH):
        db.addElementFromString(COMB_XPATH, FSD_SEED)
    for leaf, _label in FSD_NUMBERS:
        db.setValue(f'{FSD_XPATH}/{leaf}', _text(fsd.get(leaf)).strip())
    db.setValue(f'{FSD_XPATH}/fuel', _text(fsd.get('fuel')).strip())
    semi = fsd.get('semiImplicit')
    db.setValue(f'{FSD_XPATH}/semiImplicit', 'true' if semi in (True, 'true') else 'false')


def _write_salvaged(db, salvaged):
    """FF-0042: the optional element is created before its leaf is set."""
    from xml.sax.saxutils import escape
    for key in SALVAGED:
        if key not in salvaged:
            continue
        value = salvaged[key]
        if isinstance(value, bool):
            value = 'true' if value else 'false'
        value = _text(value)
        model, name = key.split('/')
        parent = f'{COMB_XPATH}/{model}'
        if not db.exists(parent):
            db.addElementFromString(COMB_XPATH, f'<{model} xmlns="https://foamflow.org"/>')
        if not db.exists(f'{parent}/{name}'):
            db.addElementFromString(parent, f'<{name} xmlns="https://foamflow.org">{escape(value)}</{name}>')
        db.setValue(f'{parent}/{name}', value)


def _write_combustion(db, values):
    workflow = values['workflow']
    c = values.get('combustion') or {}
    for key, leaf in COMB_LEAVES:
        if key in c and key != 'Cmix':  # DF-05: Cmix goes through _write_optional_leaf (module-tail _write_combustion)
            db.setValue(f'{COMB_XPATH}/{leaf}', _text(c[key]))
    coeffs = c.get('coefficients') or {}
    for key in COMB_COEFFS:
        if key in coeffs:
            model, tag = key.split('/')
            _write_optional_leaf(db, model, tag, _text(coeffs[key]).strip())
    if 'infinitelyFastChemistryC' in c:
        db.setValue(f'{COMB_XPATH}/infinitelyFastChemistry/C', _text(c['infinitelyFastChemistryC']))
    # FF-0038: a workflow that owns no combustion model resets it to `off`
    if workflow not in OWNING_WORKFLOWS or workflow in FORCED_MODEL:  # RX2-003: the zone / premixed workflows own their model
        db.setValue(f'{COMB_XPATH}/model', FORCED_MODEL.get(workflow, 'off'))
    if c.get('model') == 'fsd' and c.get('fsd') is not None and not _fsd_error(c['fsd']):
        _write_fsd(db, c['fsd'])
    if c.get('salvaged'):
        _write_salvaged(db, c['salvaged'])


def _write_single_rate(db, rate):
    """FF-0129: the element is rebuilt -- its leaves are plain xs:double,
    which `CoreDB.setValue` cannot write one by one."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    mech = SCM.REACTION_MECHANISM_XPATH
    text = ''.join(f'<{key}>{_number(rate[key])!r}</{key}>' for key in RATE_KEYS)
    db.removeElement(mech + '/singleReactionRate')
    db.addElementFromString(mech, '<singleReactionRate xmlns="https://foamflow.org">' + text + '</singleReactionRate>')


def _apply(db, values, region) -> dict:
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    workflow, mixture = values['workflow'], values['mixture']
    SCM.setWorkflowType(workflow, db=db)
    db.setValue(ModelsDB.SPECIES_MODELS_XPATH, 'on' if workflow != 'off' else 'off')
    if values.get('transport') is not None or mixture:  # RX2-015: the mixture is stored without a transport part too
        SCM.setSpeciesTransportParams(_transport_params(db, values) if values.get('transport') is not None else _mixture_params(db, values), db=db)
    if values.get('diffusivities') is not None:
        _write_diffusivities(db, values)
    if values.get('boundaries') or 'initial' in values:
        _write_composition(db, values, region)
    _write_combustion(db, values)
    if values.get('chemistry') is not None:
        SCM.setChemistryParams(values['chemistry'], db=db)
    if values.get('chemkin') is not None:
        SCM.setChemkinParams(values['chemkin'], db=db)
    if values.get('reactionList') is not None:
        SCM.setReactionList(values['reactionList'], db=db)
    if values.get('reactionMechanism') is not None:
        SCM.setReactionMechanismParams(values['reactionMechanism'], db=db)
    if _single_rate_applies(values) and _single_rate_acceptable(values.get('singleReactionRate')):
        _write_single_rate(db, values['singleReactionRate'])
    if values.get('premixed') is not None:
        SCM.setPremixedXiParams({'enabled': workflow == 'premixedXi', **values['premixed']}, db=db)
    if values.get('ignitionSites') is not None:
        SCM.setIgnitionSites(values['ignitionSites'], db=db)
    if 'mixtureType' in values:
        SCM.setMixtureType(values['mixtureType'] or 'homogeneous', db)
    if values.get('stoichiometricAFR') is not None:
        SCM.setStoichiometricAFR(float(values['stoichiometricAFR']), db)
    if values.get('mixtureRoles') is not None:
        SCM.setMixtureRoles(values['mixtureRoles'], db)
    zone = values.get('zone') or {}
    if 'cellZone' in zone:
        db.setValue(f'{COMB_XPATH}/zoneCombustion/cellZone', zone['cellZone'])
    if 'model' in zone:
        db.setValue(f'{COMB_XPATH}/zoneCombustion/model', zone['model'])
    written = {}
    if values.get('fvmodels'):
        # the solver-family predicates read the workflow written above
        from . import fvmodel_editors
        for key in FV_GROUPS:
            if key in values['fvmodels']:
                written[key] = fvmodel_editors.save(key, values['fvmodels'][key], apply_rules=False)['written']
    if 'reactionsFile' in values:
        _write_reactions_file(db, values['reactionsFile'])
    assigned = False
    if values.get('assignRegion') and mixture and workflow != 'off' and assignment_allowed(region, mixture):  # P1-09; SP-011
        RegionDB.updateMaterials(region, mixture, RegionDB.getSecondaryMaterials(region))  # FF-0006
        assigned = True
    return {'workflow': workflow, 'mixture': mixture, 'region': region, 'fvmodels_written': written,
            'region_assigned': assigned}


# ---------------------------------------------------------------------------- operations
def get(region: str = None, mixture: str = None) -> dict:
    """What the dialog opens with: the region, the workflow, the mixture
    choices, and the species and balancing specie of ``mixture`` (left out: the
    stored one)."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    from ..transaction import require_case
    db = require_case()
    rname = resolve_region(region)
    mixtures = [{'mid': str(mid), 'name': name} for mid, name, _, _ in MaterialDB.getMaterials('mixture')]
    if mixture is None:
        mixture = (SCM.getSpeciesTransportParams(db) or {}).get('mixtureMaterial') or ''
        if not mixture and _is_mixture(db, rname):
            mixture = _material(db, rname)
    elif mixture not in {m['mid'] for m in mixtures}:
        raise NotFound(f'no mixture {mixture!r}', field='mixture', choices=[m['mid'] for m in mixtures])
    species = [{'mid': str(k), 'name': v} for k, v in (_species(mixture) if mixture else {}).items()]
    return {'region': rname, 'workflow': SCM.getWorkflowType(db), 'mixture': mixture or None,
            'mixtures': mixtures, 'species': species,
            'balancing_species': SCM.balancingSpecieName(mixture, db) if mixture else ''}


def check(values: dict) -> dict:
    """The OK's refusal and the Diagnostics tab's validation lines for ``values``."""
    from pathlib import Path
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.coredb.species_combustion_model_db import (
        MULTICOMPONENT_TRANSPORT_MODELS, SpeciesCombustionModelDB as SCM, thermophysicalSimulationType)
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    from ..transaction import require_case
    values = check_values(values)
    db = require_case()
    out = {'refusal': refusal(values, db), 'errors': [], 'warnings': [w for w in [chemistry_warning(values, db)] if w], 'lines': []}  # RX2-016
    workflow = values['workflow']
    if workflow == 'off':
        out['lines'] = ['Success: Setup passes all validation checks (Workflow is off).']
        return out
    errors, warnings = out['errors'], out['warnings']
    mixture = values.get('mixture')
    if not mixture:
        if workflow != 'premixedXi':
            errors.append('Error: Workflow is active but no mixture material is selected.')
    elif len(_species(mixture)) < 1:  # SP-014: v13 runs a one-specie mixture
        errors.append('Error: Mixture contains no species. Add at least one specie to the mixture on Setup > Materials.')
    if not (SCM.balancingSpecieName(mixture, db) if mixture else '') and workflow != 'premixedXi':
        errors.append('Error: No valid default balancing species selected.')
    t = values.get('transport') or {}
    if t.get('thermophysicalTransportMode') == 'explicit':
        model = t.get('thermophysicalTransportModel')
        regime = thermophysicalSimulationType(TurbulenceModelsDB.getModel())
        valid = MULTICOMPONENT_TRANSPORT_MODELS[regime]
        if model not in valid:
            errors.append(
                "Error: transport model '%s' is not registered for simulationType '%s'. OpenFOAM v13 resolves the "
                "model name in the table for the current turbulence setting only, and a miss stops the run. Choose "
                "one of: %s." % (model, regime, ', '.join(valid)))
        for key in ('Prt', 'Sct'):
            try:
                if _number(t.get(key) or '0') <= 0:
                    errors.append(f'Error: {key} must be a positive value.')
            except (ValueError, TypeError):
                errors.append(f'Error: {key} must be a valid number.')
        if _diffusivity_kind(values) == 'D' and not (values.get('diffusivities') or {}).get('pairs'):
            errors.append("Error: transport model '%s' requires binary pair diffusivities for all species pairs."
                          % model)
    if workflow in REACTING:
        path = (values.get('reactionsFile') or '').strip()
        if path:
            if not Path(path).is_file():
                errors.append(f'Error: Reactions file not found: {path}')
        else:
            warnings.append('Warning: No reaction mechanism file specified. chemistryProperties will contain an '
                            'empty reactions block.')
    if mixture:
        for bcid, table in (values.get('boundaries') or {}).items():
            try:
                name = db.getValue(BoundaryDB.getXPath(bcid) + '/name')
            except LookupError:
                name = str(bcid)
            total = 0.0
            for text in (table or {}).values():
                try:
                    total += _number(text)
                except (ValueError, TypeError):
                    pass
            if abs(total - 1.0) > 1e-4:
                warnings.append(f"Warning: Patch '{name}' species sum is {total:.4f} (must equal 1.0).")
    out['lines'] = errors + warnings or ['Success: Setup passes all validation checks.']
    return out


def preview(values: dict, target: str) -> dict:
    """The text of ``target`` as the dialog's settings would generate it,
    staged in a transaction that is rolled back (nothing is saved)."""
    from foamflow.coredb import coredb
    from ..transaction import require_case
    if target not in PREVIEW_TARGETS:
        raise NotFound(f'no preview target {target!r}', field='target', choices=list(PREVIEW_TARGETS))
    values = check_values(values)
    require_case()
    region = resolve_region(values.get('region'))
    from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
    with coredb.temp_snapshot() as db:
        _stage_transport(db, values)
        if target == 'constant/physicalProperties':
            from foamflow.openfoam.constant.physical_properties import PhysicalProperties
            writer = PhysicalProperties(region, energy_on=True)
        elif target == 'constant/thermophysicalTransport':
            if (values.get('transport') or {}).get('thermophysicalTransportMode') == 'openfoamDefault':
                return {'target': target, 'text': OPENFOAM_DEFAULT_NOTE}
            from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
            writer = ThermophysicalTransport(region)
        else:
            from foamflow.openfoam.constant.chemistry_properties import ChemistryProperties
            writer = ChemistryProperties(region)
        writer.build()
        text = str(FoamFileGenerator(writer._data, header=writer._header))
    return {'target': target, 'text': text}


def save(values: dict) -> dict:
    """The dialog's OK: the refusals first, then every part given, in one transaction."""
    from foamflow.coredb import coredb
    values = check_values(values)
    db = coredb.CoreDB()
    found = refusal(values, db)
    if found:
        _refuse(found['field'], found['message'])
    warning = chemistry_warning(values, db)  # RX2-016
    return dict(_apply(db, values, resolve_region(values.get('region'))), warnings=[warning] if warning else [])


def save_transport(values: dict) -> dict:
    """The preview's staging (the workflow, reactions file, transport and
    diffusivities) as a save; inside an open transaction it joins it."""
    from foamflow.coredb import coredb
    values = check_values(values)
    _stage_transport(coredb.CoreDB(), values)
    return {'workflow': values['workflow'], 'mixture': values['mixture']}


def import_thermo(path: str, name: str = None, create: bool = False) -> dict:
    """The thermo-file import. Without ``create``: the plan (the species the
    file holds, the entries it could not read, the mixture name). With it: the
    new mixture is created and its mid returned."""
    from pathlib import Path
    from foamflow.coredb import coredb
    from foamflow.coredb.species_thermo_importer import SpeciesThermoImporter, SpeciesThermoImportError
    name = name or Path(path).stem or 'importedMixture'
    skipped = []
    try:
        species = SpeciesThermoImporter.parse(path, skipped=skipped)
    except SpeciesThermoImportError as exc:
        _refuse('path', str(exc), 'schema_refused', cause=exc, reason='unreadable')
    out = {'path': path, 'name': name, 'species': [s.name for s in species], 'skipped': list(skipped), 'mid': None}
    if create:
        out['mid'] = str(SpeciesThermoImporter.importIntoNewMixture(coredb.CoreDB(), path, name))
    return out


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/species_combustion_dialog.py SpeciesCombustionDialog.'
    values = Param('values', 'object', description=_VALUES_DOC)
    return [
        Operation('models.species_combustion.get', 'models', get,
                  (Param('region', 'string', required=False, nullable=True,
                         description='the region (left out: the dialog\'s choice, the first fluid mixture region)'),
                   Param('mixture', 'string', required=False, nullable=True,
                         description='a mixture mid (left out: the stored one)')),
                  result='object', errors=('not_found', 'no_case'),
                  description='{region, workflow, mixture, mixtures [{mid, name}], species [{mid, name}], '
                              'balancing_species}',
                  source=src + '_load/_mixtureChanged'),
        Operation('models.species_combustion.check', 'models', check, (values,),
                  result='object', errors=('validation_failed', 'no_case'),
                  description='{refusal {field, title, message} or null, errors, warnings, lines}: the refusal the '
                              'OK would give and the Diagnostics tab\'s validation lines',
                  source=src + 'accept/_updateValidation'),
        Operation('models.species_combustion.preview', 'models', preview,
                  (values, Param('target', 'string', description='one of ' + ', '.join(PREVIEW_TARGETS))),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description='{target, text}: the file as the settings would generate it; nothing is saved',
                  source=src + '_updatePreview'),
        Operation('models.species_combustion.save', 'models', save, (values,),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed'),
                  description='{workflow, mixture, region, fvmodels_written, region_assigned, warnings}: the OK in one '
                              'transaction (a refusal names its reason and writes nothing)',
                  writes=True, transaction='command', source=src + 'accept'),
        Operation('models.species_combustion.save_transport', 'models', save_transport, (values,),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{workflow, mixture}: the workflow, reactions file, transport and diffusivities '
                              '(the preview stages these in a transaction it rolls back)',
                  writes=True, transaction='command', source=src + '_persistCurrentSettings'),
        Operation('models.species_combustion.import_thermo', 'models', import_thermo,
                  (Param('path', 'string', description='an OpenFOAM thermo file'),
                   Param('name', 'string', required=False, nullable=True,
                         description='the new mixture name (left out: the file name)'),
                   Param('create', 'boolean', required=False, nullable=True,
                         description='true creates the mixture; left out returns the plan')),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{path, name, species, skipped, mid}: the plan, or with create the new mixture',
                  writes=True, transaction='command', source=src + '_importThermoFile'),
    ]


# local API review G-S1: models.species_combustion.save / save_transport write the workflow, species transport and
# diffusivities, combustion, chemistry and reaction mechanism, premixed, speciesModels and fvModels (all
# under /models), and a region's materials, initial and boundary composition; the get shows only the
# workflow and the mixture. Their etag covers the get plus the stored /models subtree and every region
# element (foamflow/commands/concurrency.py etag_of).
def _etag_value() -> dict:
    from lxml import etree
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    root = db.getElement('/models')
    regions = {r: etree.tostring(db.getElement(f'/regions/region[name="{r}"]'), encoding='unicode')
               for r in db.getRegions()}
    return {'get': get(), 'models': etree.tostring(root, encoding='unicode'), 'regions': regions}


from .. import concurrency as _concurrency  # noqa: E402
_concurrency.etag_of('models.species_combustion.get', _etag_value)


# T8-S6 (A4-4), T9-P (W4): species, combustion model, chemistry solver and explicit transport
# model on a solver module whose OpenFOAM 13 source has none are refused at the OK. The verdict
# and its reason are the v13 support table's (commands/models/v13_species_support.py, kind model,
# categories species / combustion / chemistry_solver / species_transport), judged on the module the
# case runs WITH these settings; the local module list this rule kept (incompressibleVoF,
# incompressibleMultiphaseVoF, incompressibleDriftFlux) is gone. A4-4: the mixture went in as a
# phase with rho 0 and v13 stopped in incompressibleTwoPhaseVoFMixture::correct.
# The table never refuses an unknown module or an unverified row (v13_support.is_supported).


def _module_now() -> str:
    """The module the stored case runs; '' when unknown or multi-region (foamMultiRun runs each fluid
    region as fluid or multicomponentFluid, coredb/region_solver_rule.py: no single module)."""
    try:
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        return '' if getattr(cmd, 'is_multi_run', False) else (getattr(cmd, 'solver_module', '') or '')
    except Exception:                                    # noqa: BLE001 - no module known: no refusal
        return ''


def no_species_refusal(values, db=None) -> dict | None:
    """The v13 support table's refusal of these values ({field, title, message}) or None."""
    from foamflow.coredb import coredb
    from .v13_species_support import refusal as table_refusal
    if (values.get('workflow') or 'off') == 'off':
        return None
    return table_refusal(values, db or coredb.CoreDB())


_refusal_before_t8_s6 = refusal


def refusal(values, db=None):  # noqa: F811 -- T8-S6 end-of-file override
    """The first refusal of the dialog's OK: species on a module without species first."""
    return no_species_refusal(values) or _refusal_before_t8_s6(values, db)



# ---------------------------------------------------------------------------- T8-S8 (RX2) rules
#: RX2-003 (FA-A02-1/2/3): the workflows that own their combustion model. v13
#: constructs zoneCombustion only from `combustionModel zoneCombustion`
#: (zoneCombustion.C:43-60) and the premixed workflow is XiFluid (XiFluid.C:49).
#: The operation applies the mapping; the dialog's combo follows it
#: (species_combustion_dialog.py `_syncCombComboToWorkflow`).
FORCED_MODEL = {'zoneCombustion': 'zoneCombustion', 'premixedXi': 'premixed'}
#: RX2-001: the models deriving from singleStepCombustion, which read one `reaction`
SINGLE_STEP_MODELS = ('diffusion', 'infinitelyFastChemistry', 'fsd')
_REGION_ZONE = 'All'  # region_db.CELL_ZONE_NAME_FOR_REGION: the whole region, not a mesh cellZone


def _mixture_params(db, values) -> dict:
    """RX2-015: the mixture (and its derived balancing specie) without a transport part."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    mixture = values['mixture']
    return {'mixtureMaterial': mixture, 'defaultSpecies': SpeciesCombustionModelDB.balancingSpecieName(mixture, db)}


def _specie_keyed(table, values, key) -> dict:
    """RX2-010: a diffusivity table keyed by specie NAME, as v13 reads it
    (Fickian.C:177-184 builds one Function2 per specie name from `Dm`, and
    :197-246 one per `a-b` pair from `D`). A specie mid -- the key `initial`
    and `boundaries` use -- is translated to its name; any other key is refused
    with the species of the mixture; a per-specie table must name every specie
    (Fickian.C:179 `forAll(species, i)` reads each with no default)."""
    mixture = values.get('mixture')
    if not mixture or not table:
        return table
    species = {str(k): v for k, v in _species(mixture).items()}
    names = list(species.values())

    def name(part, where):
        if part in names:
            return part
        if part in species:
            return species[part]
        _refuse(where, f'{part!r} is not a specie of the mixture {mixture!r} (give a specie name or mid: '
                       f'{", ".join(names)})', 'not_a_choice', reason='unknown_key')

    out = {}
    for k, v in table.items():
        where = f'diffusivities.{key}.{k}'
        if key == 'pairs':
            parts = str(k).split('-')
            if len(parts) != 2:
                _refuse(where, f'a pair is two species joined by "-", e.g. {names[0]}-{names[-1]}', 'schema_refused', reason='unknown_key')
            out['-'.join(name(p, where) for p in parts)] = v
        else:
            out[name(str(k), where)] = v
    if key == 'D':
        missing = [n for n in names if n not in out]
        if missing:
            _refuse(f'diffusivities.{key}', 'the mixture-averaged Dm table needs a value for every specie '
                    '(Fickian.C:179 reads each with no default); missing: ' + ', '.join(missing), 'missing', reason='required')
    return out


def _missing_elements(db, values, species_without_elements) -> list:
    """RX2-007: the species without elements, judged on the mixture THIS save
    sets (values['mixture']) as well as the mixtures the regions hold now; the
    region this save assigns is judged on the new mixture only."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.constant.specie_extras import mixtureElements
    mixture = values.get('mixture')
    missing = list(species_without_elements(db))
    if not mixture:
        return missing
    if values.get('assignRegion'):
        region = resolve_region(values.get('region'))
        old = _material(db, region)
        others = set()
        for rname in db.getRegions():
            for mid in [RegionDB.getMaterial(rname)] + RegionDB.getSecondaryMaterials(rname):
                if mid and mid != old and _is_mixture_mid(mid):
                    others.update(MaterialDB.getSpecies(mid).values())
        old_only = set(MaterialDB.getSpecies(old).values()) if old and _is_mixture_mid(old) else set()
        missing = [n for n in missing if n not in old_only or n in others]
    for sid, name in _species(mixture).items():
        if not mixtureElements(db, MaterialDB.getXPath(sid)) and name not in missing:
            missing.append(name)
    return missing


def _is_mixture_mid(mid) -> bool:
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    try:
        return MaterialDB.getType(mid) == MaterialType.MIXTURE
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def _stored(db, xpath, default=''):
    try:
        return db.getValue(xpath) or default
    except (LookupError, ValueError, TypeError, AttributeError):
        return default


def _model_after(values, db) -> str:
    """The combustion model this save leaves stored (the `_write_combustion` order)."""
    workflow = values.get('workflow')
    if workflow not in OWNING_WORKFLOWS:
        return 'off'
    if workflow in FORCED_MODEL:
        return FORCED_MODEL[workflow]
    c = values.get('combustion') or {}
    return c['model'] if c.get('model') else _stored(db, f'{COMB_XPATH}/model', 'off')


def _zone_names(db, region) -> list:
    try:
        return [name for _czid, name in db.getCellZones(region) if name != _REGION_ZONE]
    except (LookupError, ValueError, TypeError, AttributeError):
        return []


def zone_refusal(db, region, zone) -> str:
    """RX2-004: '' or why the zoneCombustion cell zone cannot be used:
    zoneCombustion.C:53-55 stops with "Cannot find cellZone" for a name the
    region's mesh lacks."""
    zones = _zone_names(db, region)
    if zone in zones:
        return ''
    where = f' of region "{region}"' if region else ''
    return (f'Zone combustion names the cell zone "{zone}", which the mesh{where} does not have, and OpenFOAM 13 '
            f'stops with "Cannot find cellZone" (zoneCombustion.C:53-55). Choose one of: '
            f'{", ".join(zones) if zones else "(the mesh has no cell zones; create one on the mesh first)"}.')


def _rx2_refusal(values, db):
    """The T8-S8 refusals of the OK (API and dialog alike), as {field, title, message}, or None."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    from foamflow.openfoam.v13 import reaction_rates as rr
    workflow = values.get('workflow')
    c = values.get('combustion') or {}
    # RX2-003: a workflow-owned model asked for under the Reacting workflow
    if workflow == 'reactingMulticomponent' and c.get('model') in ('zoneCombustion', 'premixed'):
        owner = {'zoneCombustion': 'Zone Combustion (zoneCombustion)', 'premixed': 'Premixed Xi (premixedXi)'}
        return {'field': 'combustion.model', 'title': 'Combustion Model',
                'message': f'The {c["model"]} combustion model belongs to the {owner[c["model"]]} workflow, which '
                           f'writes what it needs (the zone and its child model, or the premixed thermo). Choose '
                           f'that workflow, or another combustion model for the Reacting workflow.'}
    zone = values.get('zone') or {}
    if workflow == 'zoneCombustion':
        if 'cellZone' in zone:
            name = _text(zone['cellZone']).strip()
        else:
            name = _stored(db, f'{COMB_XPATH}/zoneCombustion/cellZone').strip()
        text = zone_refusal(db, resolve_region(values.get('region')), name) if name else ''
        if text:
            return {'field': 'zone.cellZone', 'title': 'Zone Combustion', 'message': text}
    # RX2-005: every reaction row as v13 reads it
    rows = values.get('reactionList')
    phase = _mixture_phase(values.get('mixture'))
    for i, row in enumerate(rows or []):
        text = rr.row_problem(row)
        rtype = str(row.get('type') or '') if isinstance(row, dict) else ''
        if not text and rtype in rr.LIQUID_ONLY_TYPES and phase != 'liquid':
            text = f'{rtype} is built for liquid mixtures only (makeReactions.C:168)'
        if not text and rtype in rr.GAS_ONLY_TYPES and phase == 'liquid':
            text = f'{rtype} is built for gas mixtures only (makeReactions.C:175-180)'
        if text:
            return {'field': f'reactionList[{i}]', 'title': 'Reaction List',
                    'message': f'Reaction row {i + 1}: {text}. Correct the row, or disable it.'}
    if workflow not in REACTING:
        return None
    model = _model_after(values, db)
    from foamflow.openfoam.v13.combustion_registry import effective_combustion_model
    child = zone.get('model') or _stored(db, f'{COMB_XPATH}/zoneCombustion/model', 'PaSR')
    effective = effective_combustion_model(child) if model == 'zoneCombustion' else model
    # RX2-001: a single-step model reads one reaction
    mode = (values.get('reactionMechanism') or {}).get('mode') or SCM.getReactionMechanismParams(db).get('mode')
    if mode == 'reactionList' and effective in SINGLE_STEP_MODELS:
        listed = rows if rows is not None else SCM.getReactionList(db)
        enabled = [r for r in listed if isinstance(r, dict) and r.get('enabled') is not False]
        if len(enabled) != 1:
            return {'field': 'reactionList', 'title': 'Reaction List',
                    'message': f'The {effective} combustion model is a single-step model: OpenFOAM 13 reads ONE '
                               f'reaction (singleStepCombustion.C:133), and the reaction list has {len(enabled)} '
                               f'enabled rows. Leave exactly one row enabled, use the single-reaction mode, or '
                               f'choose a chemistry model (laminar, PaSR, EDC) that reads the whole list.'}
    return None


def _mixture_phase(mixture) -> str:
    """'liquid', 'gas' or '' (unknown) for the reaction-type gating (makeReactions.C:168, :175)."""
    if not mixture:
        return ''
    from foamflow.base.material.material import Phase
    from foamflow.coredb.material_db import MaterialDB
    try:
        return 'liquid' if MaterialDB.getPhase(mixture) == Phase.LIQUID else 'gas'
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


def chemistry_warning(values, db) -> str:
    """RX2-016: '' or the warning for a finite-rate combustion model (laminar,
    PaSR, EDC, or a zoneCombustion child of those) saved with chemistry off:
    chemistryModel.C:586 returns at once when `chemistry` is off, so the case
    runs and nothing reacts. A warning, not a refusal: the save is accepted
    (an API build may set the model before it turns chemistry on); the save
    result and the check carry it, and the dialog's OK shows it."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    if values.get('workflow') not in REACTING:
        return ''
    model = _model_after(values, db)
    zone = values.get('zone') or {}
    child = zone.get('model') or _stored(db, f'{COMB_XPATH}/zoneCombustion/model', 'PaSR')
    chem = values.get('chemistry')
    if chem is not None and 'enabled' in chem:
        chem_on = chem.get('enabled')
    else:
        chem_on = SCM.getChemistryParams(db).get('enabled')
    if model in ('off', 'none', 'premixed') or chem_on or not _uses_chemistry(model, child):
        return ''
    from foamflow.openfoam.v13.combustion_registry import effective_combustion_model
    effective = effective_combustion_model(child) if model == 'zoneCombustion' else model
    return (f'Warning: the {effective} combustion model takes its reaction rates from the chemistry model, and with '
            f'chemistry off OpenFOAM 13 computes none (chemistryModel.C:586 returns at once), so the case runs and '
            f'nothing reacts. Turn chemistry on, or choose a single-step model (diffusion, infinitely fast '
            f'chemistry).')


# ------------------------------------------------------- RX1-009 / RX1-010 (T8-S9; module tail)
# Two transport refusals at save, in the operation the dialog's OK and an API
# client both call (refusal() is read by save and check at call time). The
# decisions are validation/species_transport_rules.py's; generation keeps its
# backstops (the validator for the regime, the adapters' one file rule).
_refusal_before_rx1 = refusal


def _transport_refusal(values, db=None):
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    from foamflow.openfoam.validation import species_transport_rules as rules
    t = values.get('transport') or {}
    if not t or values.get('workflow') in ('off', 'premixedXi'):
        return None
    stored = SCM.getSpeciesTransportParams(db)
    title = 'Thermophysical Transport'
    mode = t.get('thermophysicalTransportMode') or stored.get('thermophysicalTransportMode')
    if mode == rules.EXPLICIT and ('thermophysicalTransportModel' in t or 'thermophysicalTransportMode' in t):
        model = t.get('thermophysicalTransportModel') or stored.get('thermophysicalTransportModel')
        text = rules.explicit_model_refusal(model, rules.current_regime())       # RX1-009
        if text:
            return {'field': 'transport.thermophysicalTransportModel', 'title': title, 'message': text}
    got = rules.default_mode_refusal(t, stored)                                   # RX1-010
    if got:
        return {'field': f'transport.{got[0]}', 'title': title, 'message': got[1]}
    return None


def refusal(values, db=None):      # noqa: F811
    """The first refusal of the dialog's OK, as {field, title, message}, or None."""
    return _refusal_before_rx1(values, db) or _transport_refusal(values, db)


refusal.__wrapped__ = _refusal_before_rx1


# ---- T9-P (W4): models.species_combustion.offered, what the v13 support table accepts ----------------
# Read from the table (kind model: species, combustion, chemistry_solver, species_transport) by
# commands/models/v13_species_support; the dialog greys or hides what it refuses. Appended so no cited
# line moves.
_operations_before_t9_p = operations


def operations() -> list:  # noqa: F811 - see above
    from .v13_species_support import operation
    return [*_operations_before_t9_p(), operation()]


operations.__wrapped__ = _operations_before_t9_p


# ---- T9-P2 (owner, 2026-11-24): a combustion model on an Euler-Euler (multiphaseEuler) case ---------------
# OpenFOAM 13 runs combustion in multiphaseEuler per reacting phase: phase type reactingPhaseModel
# (phaseModels.C:228-253: MulticomponentPhaseModel<ThermalPhaseModel<ReactingPhaseModel<MovingPhaseModel<
# ThermoPhaseModel<phaseModel, rhoFluidMulticomponentThermo>>>>>), which builds the combustion model
# (ReactingPhaseModel.C:44). The model chosen here runs in the phase whose material is the mixture
# (constant/phase_combustion_properties.py model_phase_writers writes its files). Refused at the OK, in the
# operation the dialog and an API client both call: a mixture that is no phase of the region, and a
# reacting phase that would be isothermal (v13 has no isothermal reacting phase). The combustion model
# itself is the v13 support table's (combustion rows of multiphaseEuler; FSD is refused there).
_refusal_before_t9_p2 = refusal


def euler_combustion_refusal(values, db=None):
    """{field, title, message} or None: the Euler-Euler half of the OK's refusal."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.phase_combustion_properties import phase_of_material
    if (values.get('workflow') or 'off') not in REACTING:
        return None
    db = db or coredb.CoreDB()
    if _model_after(values, db) in ('', 'off', 'none', 'premixed'):
        return None
    try:
        if not ModelsDB.anyEulerEulerRegion(db):
            return None
    except (LookupError, ValueError, TypeError, AttributeError):
        return None
    try:
        if not db.getRegions():
            return None
    except (LookupError, AssertionError, AttributeError):
        return None
    region = resolve_region(values.get('region'))      # '' is the single region's name
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB as SCM
    mixture = values.get('mixture') or (SCM.getSpeciesTransportParams(db) or {}).get('mixtureMaterial') or ''
    phase = phase_of_material(region, mixture)
    if not phase:
        try:
            mids = [RegionDB.getMaterial(region)] + list(RegionDB.getSecondaryMaterials(region))
            phases = ', '.join(MaterialDB.getOpenfoamName(m) for m in mids)
            name = MaterialDB.getName(mixture) if mixture else '(none)'
        except Exception:                                # noqa: BLE001 - names are only for the message
            phases, name = '', str(mixture or '(none)')
        return {'field': 'mixture', 'title': TITLE_EULER,
                'message': f'On Euler-Euler multiphase OpenFOAM 13 runs the combustion model in a reacting phase '
                           f'(reactingPhaseModel, ReactingPhaseModel.C:44): the phase whose material is the '
                           f'species mixture. The mixture {name} is not a phase of region {region}. Accepted with: '
                           f'the mixture of one of its phases ({phases}), or the mixture made a phase in '
                           f'Models > Multiphase.'}
    from foamflow.openfoam.constant.euler_phase_type import REACTING as REACTING_TYPES, chosen_phase_type
    chosen = chosen_phase_type(region, phase, db)      # T9-P2b: a Phase type chosen in Models > Multiphase
    if chosen and chosen not in REACTING_TYPES:
        return {'field': 'mixture', 'title': TITLE_EULER,
                'message': f'The combustion model runs in the phase whose material is the mixture, {phase}, and '
                           f'its Phase type is {chosen}, which builds no combustion model (only '
                           f'reactingPhaseModel does, ReactingPhaseModel.C:44). Accepted with: reactingPhaseModel '
                           f'or the automatic type for {phase} (Models > Multiphase, phase table), or the mixture '
                           f'of another phase.'}
    base = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler'
    try:
        if db.exists(base + '/isothermal'):
            isothermal = db.getBool(base + '/isothermal')
        else:
            isothermal = not ModelsDB.isEnergyModelOn(db)
    except (LookupError, ValueError, TypeError, AttributeError):
        isothermal = False
    if isothermal:
        return {'field': 'workflow', 'title': TITLE_EULER,
                'message': f'The reacting phase {phase} would be isothermal, and OpenFOAM 13 has no isothermal '
                           f'reacting phase (reactingPhaseModel is built on ThermalPhaseModel, phaseModels.C:228-253). '
                           f'Accepted with: energy on (Models > Energy) and the Multiphase isothermal option off.'}
    return None


TITLE_EULER = 'Combustion (Euler-Euler)'


def refusal(values, db=None):      # noqa: F811
    """The first refusal of the dialog's OK, as {field, title, message}, or None."""
    return _refusal_before_t9_p2(values, db) or euler_combustion_refusal(values, db)


refusal.__wrapped__ = _refusal_before_t9_p2


# ---------------------------------------------------------------------------- DF-05 (GW.6)
# Owner yes 2026-12-07: PaSR reads Cmix with no default (v13 src/combustionModels/PaSR/PaSR.C:52,
# lookup<scalar>("Cmix")). The field starts empty; while the combustion model is PaSR on a reacting
# workflow the OK refuses a blank Cmix (the v13 PaSR tutorials aachenBomb, simplifiedSiwek and
# reverseBurner use 1.0; that is the placeholder, never stored).
_refusal_before_df05 = refusal


def _pasr_cmix_refusal(values, db=None):
    from foamflow.coredb import coredb
    if values.get('workflow') not in REACTING:
        return None
    c = values.get('combustion') or {}
    db = db or coredb.CoreDB()
    def stored(leaf):
        try:
            return db.getValue(f'{COMB_XPATH}/{leaf}') or ''
        except Exception:  # noqa: BLE001 - absent leaf
            return ''
    model = c['model'] if 'model' in c else stored('model')
    if model != 'pasr':
        return None
    cmix = _text(c['Cmix']) if 'Cmix' in c else stored('pasr/Cmix')
    if str(cmix).strip():
        return None
    return {'field': 'combustion.Cmix', 'title': 'PaSR Cmix',
            'message': 'Cmix is required by PaSR (OpenFOAM 13 reads it with no default, PaSR.C:52). Enter a '
                       'mixing constant, e.g. 1.0 (the v13 PaSR tutorials use 1.0).'}


def refusal(values, db=None):  # noqa: F811 -- DF-05 end-of-file override
    return _refusal_before_df05(values, db) or _pasr_cmix_refusal(values, db)


_write_combustion_before_df05 = _write_combustion


def _write_combustion(db, values):  # noqa: F811 -- DF-05 end-of-file override
    """DF-05: Cmix is written on its own key, so a blank one removes the leaf (absent = blank)."""
    _write_combustion_before_df05(db, values)
    c = values.get('combustion') or {}
    if 'Cmix' in c:
        _write_optional_leaf(db, 'pasr', 'Cmix', _text(c['Cmix']).strip())


# ---------------------------------------------------------------------------- DF-05 for a zoneCombustion child (fx8)
# OpenFOAM 13 zoneCombustion builds its submodel with combustionModel::New(thermo, turb, "zoneCombustionProperties")
# (src/combustionModels/zoneCombustion/zoneCombustion.C:130-137), which reads constant/zoneCombustionProperties
# (combustionModelNew.C:42-54); the submodel's coefficients are that file's <type>Coeffs (combustionModel.C:86,
# optionalSubDict). A PaSR submodel therefore reads Cmix there with no default (PaSR.C:52), exactly as a plain PaSR
# reads it from combustionProperties. The dialog shows the one PaSR Cmix field for both (FA-A02-1) and the writer puts
# it in PaSRCoeffs of zoneCombustionProperties (CombustionProperties._child_model_data); until now the OK refused a
# blank Cmix only for model == pasr, so a zoneCombustion with the PaSR submodel was refused only at Generate.
_pasr_cmix_refusal_before_zone_child = _pasr_cmix_refusal


def _zone_child_is_pasr(values, db) -> bool:
    """True when this save leaves zoneCombustion stored with PaSR as its submodel."""
    if _model_after(values, db) != 'zoneCombustion':
        return False
    zone = values.get('zone') or {}
    child = zone['model'] if zone.get('model') else _stored(db, f'{COMB_XPATH}/zoneCombustion/model', 'PaSR')
    from foamflow.openfoam.v13.combustion_registry import combustion_key
    return (combustion_key(_text(child)) or _text(child)) == 'pasr'


def _pasr_cmix_refusal(values, db=None):  # noqa: F811 -- fx8 end-of-file override
    refused = _pasr_cmix_refusal_before_zone_child(values, db)
    if refused is not None or values.get('workflow') not in REACTING:
        return refused
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    if not _zone_child_is_pasr(values, db):
        return None
    c = values.get('combustion') or {}
    cmix = _text(c['Cmix']) if 'Cmix' in c else _stored(db, f'{COMB_XPATH}/pasr/Cmix', '')
    if str(cmix).strip():
        return None
    return {'field': 'combustion.Cmix', 'title': 'PaSR Cmix',
            'message': 'Cmix is required by PaSR, the Zone Combustion submodel (OpenFOAM 13 reads it from PaSRCoeffs '
                       'in zoneCombustionProperties with no default, PaSR.C:52; zoneCombustion.C:130-137). Enter a '
                       'mixing constant, e.g. 1.0 (the v13 PaSR tutorials use 1.0), or choose another submodel.'}


_pasr_cmix_refusal.__wrapped__ = _pasr_cmix_refusal_before_zone_child


# ---------------------------------------------------------------------------- v13 audit item 25 at save (fx8)
# Owner yes 2026-12-08 (audit 25, DF-21): an empty per-specie Dm stays empty -- the dialog sends None for the row
# (species_combustion_dialog.py, "empty stays empty"), SpeciesCombustionModelDB.setSpeciesDiffusivities leaves the Dm
# attribute out, and Generate refuses it (thermophysical_transport.py _dmOrRefuse; Fickian.C:176-193 reads each Dm
# with no default). `_numbers` refused that None at save ("a number is required, not None"), so Save and the preview
# failed before the Generate refusal could speak. Only the Dm table (`diffusivities.D`, read by _write_diffusivities)
# passes an empty row through; a non-numeric value is still refused, and every other table is unchanged.
_numbers_before_fx8 = _numbers


def _empty_dm(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _numbers(table, where) -> dict:  # noqa: F811 -- fx8 end-of-file override
    if where != 'diffusivities.D':
        return _numbers_before_fx8(table, where)
    table = table or {}
    given = _numbers_before_fx8({k: v for k, v in table.items() if not _empty_dm(v)}, where)
    return {k: (None if _empty_dm(v) else given[k]) for k, v in table.items()}


_numbers.__wrapped__ = _numbers_before_fx8


# ---------------------------------------------------------------------------- fx11 (FF-0950): a writer refusal in the preview
# The case writers refuse with a ValueError carrying the Generate text (e.g. thermophysical_transport.py _dmOrRefuse:
# a Fickian Dm row stored empty, Fickian.C:176-193). The preview answered that refusal as an internal_error, while the
# dialog's Preview tab shows it as "<Preview Generation Error: ...>" (species_combustion_dialog.py _updatePreview).
# A writer refusal is not an internal error: the preview answers it as the dialog shows it, with ``generated`` false
# and the writer's own text in ``refusal`` (the readout form of commands/dynamic_mesh/readout_rules.py dict_preview).
# Any other exception still reaches the caller. Appended so no cited line moves.
PREVIEW_REFUSED = '<Preview Generation Error: {}>'
_preview_before_fx11 = preview


def preview(values: dict, target: str) -> dict:  # noqa: F811 -- fx11 end-of-file override
    """The text of ``target`` as the dialog's settings would generate it (nothing is saved). When the case writer
    refuses the settings, ``text`` is the dialog's line ``<Preview Generation Error: <the refusal>>``, ``generated``
    is false and ``refusal`` is the writer's text (what Generate would say, with what makes the input accepted)."""
    from ..errors import CommandError
    try:
        return _preview_before_fx11(values, target)
    except CommandError:
        raise
    except ValueError as e:
        return {'target': target, 'text': PREVIEW_REFUSED.format(e), 'generated': False, 'refusal': str(e)}


preview.__wrapped__ = _preview_before_fx11


# GW.7 PF-36: cTauChem of the EulerImplicit chemistry solver (v13 EulerImplicit.C:39-42, no default)
def _c_tau_chem_refusal(values):
    from foamflow.openfoam.constant.chemistry_properties import cTauChemRefusal
    text = cTauChemRefusal(values.get('chemistry'))
    return {'field': 'chemistry.cTauChem', 'title': 'Chemistry Solver (EulerImplicit)', 'message': text} if text else None


_refusal_before_pf36 = refusal


def refusal(values, db=None):      # noqa: F811 -- GW.7 PF-35 / PF-36
    bad = _refusal_before_pf36(values, db) or _c_tau_chem_refusal(values)
    if bad and bad.get('field') == 'chemistry.tdac' and str(bad.get('message')).startswith('ISAT'):
        return {**bad, 'title': 'Chemistry Tabulation (ISAT)'}
    return bad


refusal.__wrapped__ = _refusal_before_pf36
