import logging
from foamflow.coredb import coredb; from foamflow.coredb.isat_controls import ISAT_LEAVES  # noqa: E702
from foamflow.coredb.combustion_model_db import (
    XiModel, SuModel, XiEqModel, FlameSpeedCorrelation,
)

logger = logging.getLogger(__name__)

# The four premixed-Xi runtime-selection tables, and the pre-v53 names that map
# onto them. Kept here, next to the only reader/writer of these leaves, so the
# GUI, the DB layer and constant/combustionProperties cannot drift apart.
V13_XI_MODELS = tuple(m.value for m in XiModel)
V13_SU_MODELS = tuple(m.value for m in SuModel)
V13_XIEQ_MODELS = tuple(m.value for m in XiEqModel)
V13_LAMINAR_FLAME_SPEEDS = tuple(m.value for m in FlameSpeedCorrelation)

LEGACY_XI_MODELS = {'algebraic': 'equilibrium', 'fixed': 'uniformConstant'}
LEGACY_FLAME_SPEEDS = {'Gulders': 'Gulder', 'GuldersEGR': 'Gulder'}
# Before v53 the "Su Model" control actually chose the XiEq correlation, while
# the writer hard-coded laminarFlameSpeed model 'unstrained'. Those were its
# only two values -- v13's third XiEq type, `instability`, was never reachable
# and is a wrapper needing a nested `equilibrium` block, so it is not listed.
LEGACY_SU_AS_XIEQ = {'Gulders': 'Gulder', 'constant': 'constant'}


def normaliseTypeName(value: str, valid: tuple, legacy: dict, fallback: str,
                      what: str) -> str:
    """Coerce a model name to one v13 can construct, never in silence.

    Values reach these leaves without passing through migrate() -- the tutorial
    authoring plans write raw xpaths -- so both the setter and the writer apply
    this. A pre-v13 name is translated; anything else falls back and warns,
    because emitting it unchanged is a solver abort at model construction.
    """
    if value in valid:
        return value
    mapped = legacy.get(value)
    if mapped is None:
        logger.warning("%s %r is not an OpenFOAM v13 type name; using %r",
                       what, value, fallback)
        return fallback
    logger.info("%s %r is a pre-v13 name; using %r", what, value, mapped)
    return mapped


class SpeciesCombustionModelDB:
    WORKFLOW_XPATH = '/models/speciesCombustionWorkflow'
    SPECIES_TRANSPORT_XPATH = '/models/speciesTransport'
    SPECIES_DIFF_XPATH = '/models/speciesDiffusionCoefficients'
    BINARY_DIFF_XPATH = '/models/binaryDiffusionCoefficients'
    CHEMISTRY_XPATH = '/models/chemistry'
    PREMIXED_XI_XPATH = '/models/premixedXi'

    # ── Category-based mixture thermo (v44) ──────────────────────────────────
    # The ONLY mixtureType branching in the whole feature: a mixture type maps to
    # its v13 heheuPsiThermo label and to the set of roles (mixture blocks) it
    # requires. No tutorial/case names, no fuel names anywhere.
    MIXTURE_LABELS = {
        'homogeneous':        'homogeneousMixture',
        'inhomogeneous':      'inhomogeneousMixture',
        'leanInhomogeneous':  'leanInhomogeneousMixture',
        'inhomogeneousEGR':   'inhomogeneousEGRMixture',
    }
    REQUIRED_ROLES = {
        'homogeneous':        ('reactants', 'products'),
        'inhomogeneous':      ('fuel', 'oxidant', 'burntProducts'),
        'leanInhomogeneous':  ('fuel', 'oxidant', 'burntProducts'),
        'inhomogeneousEGR':   ('fuel', 'oxidant', 'burntProducts'),
    }

    @classmethod
    def getWorkflowType(cls, db=None) -> str:
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.WORKFLOW_XPATH + '/workflowType') or 'off'
        except LookupError as e:
            logger.debug(f"WorkflowType lookup failed: {e}")
            return 'off'

    @classmethod
    def setWorkflowType(cls, workflow: str, db=None):
        if db is None:
            import warnings
            warnings.warn("setWorkflowType without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.WORKFLOW_XPATH + '/workflowType', workflow)

    @classmethod
    def getSpeciesTransportParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.SPECIES_TRANSPORT_XPATH
        from foamflow.coredb.models_db import _leaf  # FF-0117
        try:
            return {
                'enabled': db.getValue(xp + '/enabled') == 'true',
                'mixtureMaterial': db.getValue(xp + '/mixtureMaterial') or '',
                'defaultSpecies': cls.balancingSpecieName(db.getValue(xp + '/mixtureMaterial') or '', db),  # FF-0098: derived
                'defaultSpeciesCalculated': (db.exists(xp + '/defaultSpeciesCalculated')
                                            and db.getValue(xp + '/defaultSpeciesCalculated') == 'true'),
                'compositionInputMode': db.getValue(xp + '/compositionInputMode') or 'massFraction',
                # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
                'diffusionModel': db.getValue(xp + '/diffusionModel') or 'FickianFourier',
                'mixtureDiffusionCoefficients': db.getValue(xp + '/mixtureDiffusionCoefficients') == 'true',
                'thermalDiffusion': db.getValue(xp + '/thermalDiffusion') == 'true',
                'thermophysicalTransportMode': db.getValue(xp + '/thermophysicalTransportMode') or 'openfoamDefault',
                'thermophysicalTransportModel': db.getValue(xp + '/thermophysicalTransportModel') or 'unityLewisEddyDiffusivity',
                'Prt': _leaf(db, xp + '/Prt', 1.0, float),
                'Sct': _leaf(db, xp + '/Sct', 0.7, float),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.error(f"SpeciesTransportParams lookup failed: {e}")
            return {  # FF-0117: the STORED switch, never a hardcoded off
                'enabled': _leaf(db, xp + '/enabled', '') == 'true',
                'mixtureMaterial': '',
                'defaultSpecies': '',
                'defaultSpeciesCalculated': False,
                'compositionInputMode': 'massFraction',
                # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
                'diffusionModel': 'FickianFourier',
                'mixtureDiffusionCoefficients': True,
                'thermalDiffusion': False,
                'thermophysicalTransportMode': 'openfoamDefault',
                'thermophysicalTransportModel': 'unityLewisEddyDiffusivity',
                'Prt': 1.0, 'Sct': 0.7,
            }

    @classmethod
    def setSpeciesTransportParams(cls, params: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setSpeciesTransportParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.SPECIES_TRANSPORT_XPATH
        if 'enabled' in params:
            db.setValue(xp + '/enabled', 'true' if params['enabled'] else 'false')
        if 'mixtureMaterial' in params:
            # A carrier may have valid imported thermo without a matching GUI
            # material-library id.  QComboBox.currentData() is then None; do
            # not pass that through CoreDB.validate(), which expects text.
            db.setValue(xp + '/mixtureMaterial', params['mixtureMaterial'] or '')
        if 'defaultSpecies' in params:
            db.setValue(xp + '/defaultSpecies', params['defaultSpecies'] or '')
        if 'defaultSpeciesCalculated' in params:
            db.setValue(xp + '/defaultSpeciesCalculated',
                        'true' if params['defaultSpeciesCalculated'] else 'false')
        if 'compositionInputMode' in params:
            db.setValue(xp + '/compositionInputMode', params['compositionInputMode'])
        # SP-013 / AB1.FXP2: normalizeFractions is not written; v13 has no such keyword
        # (df3b1e64 dropped it from the schema), so a stored value would be an orphan leaf.
        if 'diffusionModel' in params:
            db.setValue(xp + '/diffusionModel', params['diffusionModel'])
        if 'mixtureDiffusionCoefficients' in params:
            db.setValue(xp + '/mixtureDiffusionCoefficients', 'true' if params['mixtureDiffusionCoefficients'] else 'false')
        if 'thermalDiffusion' in params:
            db.setValue(xp + '/thermalDiffusion', 'true' if params['thermalDiffusion'] else 'false')
        if 'thermophysicalTransportMode' in params:
            db.setValue(xp + '/thermophysicalTransportMode', params['thermophysicalTransportMode'])
        if 'thermophysicalTransportModel' in params:
            db.setValue(xp + '/thermophysicalTransportModel', params['thermophysicalTransportModel'])
        if 'Prt' in params:
            db.setValue(xp + '/Prt', str(params['Prt']).removesuffix('.0'))
        if 'Sct' in params:
            db.setValue(xp + '/Sct', str(params['Sct']))

    @classmethod
    def getChemistryParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.CHEMISTRY_XPATH
        from foamflow.coredb.models_db import _cast, _leaf  # FF-0117
        # FF-H662.  There is deliberately no fallback to the legacy
        try:
            # /models/combustionModels/chemistry subtree in this block.
            # CoreDB.getValue never returns None: it returns '' for empty
            # text and RAISES LookupError for an absent leaf, which the
            # handler below catches.  So the four `is None` fallbacks that
            # stood here could not run.  Their input was inert seed
            # boilerplate too -- legacy `enabled = on` in all 203 corpus
            # files, current `enabled = false` in 199 of them -- and a
            # fallback made reachable would switch chemistry ON in those
            # projects.  The branches were deleted rather than revived, and
            # the seed document no longer writes the legacy subtree.
            enabled = db.getValue(xp + '/enabled') == 'true'

            solver = db.getValue(xp + '/solver')

            # A project saved before /models/chemistry existed is protected
            # by the XSD's default="chemistryModel" on this leaf, not by a
            # translation of the legacy `standard` (FF-0062).
            method = db.getValue(xp + '/method')

            # An empty value is defaulted to 1e-7 by `_cast` below,
            initial_dt_val = db.getValue(xp + '/initialChemicalTimeStep')
            # for this one key only (FF-0117) -- the value the deleted
            # fallback would have supplied, so a project that stored no
            # initial step reads the same number it did before FF-H662.

            params = {
                'enabled': enabled,
                'solver': solver,
                'method': method,
                'initialChemicalTimeStep': _cast(
                    initial_dt_val, 1e-7, float, xp + '/initialChemicalTimeStep'),
                'maxChemicalTimeStep': _leaf(  # DF-06: absent = None, not written
                    db, xp + '/maxChemicalTimeStep', None, float),
                'log': db.getValue(xp + '/log') == 'true',
                'cpuLoad': db.getValue(xp + '/cpuLoad') == 'true',
                'jacobian': db.getValue(xp + '/jacobian') or 'fast',
            }
            # GG-134: None = not written (v13 lookupOrDefault great,
            # basicChemistryModel.C:69).
            if _leaf(db, xp + '/maxChemicalTimeStepUnlimited', '') == 'true':
                params['maxChemicalTimeStep'] = None
            # Optional ODE integrator selection (v46+ schema): stiff mechanisms
            # (GRI/n-heptane) need seulex; chemistry_properties falls back to
            # its own defaults when these are absent.
            for key, xpname in (('odeSolver', 'odeSolver'),
                                ('odeAbsTol', 'odeAbsTol'),
                                ('odeRelTol', 'odeRelTol'), ('cTauChem', 'cTauChem')):
                try:
                    v = db.getValue(xp + '/' + xpname)
                except (LookupError, ValueError, TypeError):
                    v = None
                if v:
                    params[key] = v
            # GG-172/341: optional TDAC block; absent = no reduction/tabulation.
            # Read through getValue (LookupError = absent), as the ODE leaves are.
            tdac = {}
            for k, d in (('reductionTolerance', '1e-4'),
                         ('tabulationTolerance', '3e-3'),
                         ('initialSet', '')):
                try:
                    tdac[k] = db.getValue(xp + '/tdac/' + k) or d
                except (LookupError, ValueError, TypeError):
                    tdac = None
                    break
            if tdac:
                # MOD-029: optional per-method leaves; present only when stored.
                for k in cls._TDAC_OPTIONAL:
                    try:
                        v = db.getValue(xp + '/tdac/' + k)
                    except (LookupError, ValueError, TypeError):
                        continue
                    if v:
                        tdac[k] = v
                params['tdac'] = tdac
            return params
        except (LookupError, ValueError, TypeError) as e:
            logger.error(f"ChemistryParams lookup failed: {e}")
            return {  # FF-0117: the STORED switch, never a hardcoded off
                'enabled': _leaf(db, xp + '/enabled', '') == 'true',
                'solver': 'ode', 'method': 'chemistryModel',
                'initialChemicalTimeStep': 1e-7,
                'maxChemicalTimeStep': None,  # DF-06: v13 great, not written
                'log': False, 'cpuLoad': False, 'jacobian': 'fast'
            }

    @classmethod
    def setChemistryParams(cls, params: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setChemistryParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.CHEMISTRY_XPATH
        if 'enabled' in params:
            db.setValue(xp + '/enabled', 'true' if params['enabled'] else 'false')
        if 'solver' in params:
            db.setValue(xp + '/solver', params['solver'])
        if 'method' in params:
            db.setValue(xp + '/method', params['method'])
        if 'initialChemicalTimeStep' in params:
            db.setValue(xp + '/initialChemicalTimeStep', str(params['initialChemicalTimeStep']))
        if 'maxChemicalTimeStep' in params:
            # GG-134: None = unlimited (not written). The flag sits right after
            # maxChemicalTimeStep, where the schema sequence puts it; the
            # stored step is left as it was.
            unl, step = xp + '/maxChemicalTimeStepUnlimited', xp + '/maxChemicalTimeStep'
            if params['maxChemicalTimeStep'] is None:
                if not db.exists(step):
                    pass  # DF-06: absent = unlimited (v13 great); nothing to store
                elif not db.exists(unl):
                    _gw6AddAfter(db, step, 'maxChemicalTimeStepUnlimited', 'true')
                else:
                    db.setValue(unl, 'true')
            else:
                if db.exists(unl):
                    db.removeElement(unl)
                _gw6EnsureMaxStep(db, xp)  # DF-06: created after initialChemicalTimeStep (schema order)
                db.setValue(step, str(params['maxChemicalTimeStep']))
        if 'log' in params:
            db.setValue(xp + '/log', 'true' if params['log'] else 'false')
        if 'cpuLoad' in params:
            db.setValue(xp + '/cpuLoad', 'true' if params['cpuLoad'] else 'false')
        if 'jacobian' in params:
            db.setValue(xp + '/jacobian', params['jacobian'])
        # Optional ODE integrator overrides (v46+): create-on-write since the
        # elements are minOccurs=0 on older configs.
        for key in ('odeSolver', 'odeAbsTol', 'odeRelTol'):
            if key in params and params[key] in (None, ''):
                # FA-A18-3: a cleared box removes the stored value.
                if db.exists(xp + '/' + key):
                    db.removeElement(xp + '/' + key)
                continue
            if key in params and params[key] not in (None, ''):
                if not db.exists(xp + '/' + key):
                    # Schema order jacobian, odeSolver, odeAbsTol, odeRelTol,
                    # tdac, externalDataFiles: insert after the nearest
                    # earlier sibling, not at the end (GG-172/341).
                    from lxml import etree
                    order = ('jacobian', 'odeSolver', 'odeAbsTol', 'odeRelTol')
                    new = etree.fromstring(f'<{key} xmlns="https://foamflow.org"/>')
                    for prev in reversed(order[:order.index(key)]):
                        if db.exists(xp + '/' + prev):
                            db.getElement(xp + '/' + prev).addnext(new)
                            break
                    else:
                        db.addElementFromString(
                            xp, f'<{key} xmlns="https://foamflow.org"/>')
                db.setValue(xp + '/' + key, str(params[key]))
        _setCTauChem(db, xp, params)  # GW.7 PF-36
        cls._setTdac(db, xp, params['tdac']) if 'tdac' in params else None

    # MOD-029: schema order of the optional tdac leaves (after initialSet).
    _TDAC_OPTIONAL = ('reductionMethod', 'automaticSIS', 'fuelSpecies',
                      'forceFuelInclusion', 'phiTol', 'NOxThreshold',
                      'NGroupBased', 'sortPart') + ISAT_LEAVES

    @staticmethod
    def _setTdac(db, xp, tdac):
        """GG-172/341. None removes the block; a dict writes it in schema
        order (after the ODE leaves, before externalDataFiles)."""
        from lxml import etree
        if db.exists(xp + '/tdac'):
            db.removeElement(xp + '/tdac')
        if not tdac:
            return
        ns = 'https://foamflow.org'
        el = etree.Element(f'{{{ns}}}tdac')

        def _leaf(k, text):
            # Detached element built with Element+append (the lxml shortcut
            # is barred here by testDBHelpersDoNotUseSubElement); attached by
            # addnext/append below, inside the caller's transaction.
            child = etree.Element(f'{{{ns}}}{k}')
            child.text = text
            el.append(child)

        for k, d in (('reductionTolerance', '1e-4'),
                     ('tabulationTolerance', '3e-3'),
                     ('initialSet', '')):
            _leaf(k, str(tdac.get(k) or d) or None)
        for k in SpeciesCombustionModelDB._TDAC_OPTIONAL:
            if tdac.get(k):
                _leaf(k, str(tdac[k]))
        for prev in ('odeRelTol', 'odeAbsTol', 'odeSolver', 'jacobian'):
            if db.exists(xp + '/' + prev):
                db.getElement(xp + '/' + prev).addnext(el)
                return
        db.getElement(xp).append(el)

    # Gulders laminar-flame-speed correlation coefficients consumed by
    # CombustionPropertiesXi.build(); defaults mirror the schema/writer fallbacks.
    GULDERS_COEFFS = ('W', 'eta', 'xi', 'alpha', 'beta')
    _GULDERS_DEFAULTS = {'W': 0.446, 'eta': 0.12, 'xi': 4.95, 'alpha': 1.77, 'beta': -0.2}

    @classmethod
    def getPremixedXiParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.PREMIXED_XI_XPATH

        def _num(path, default):
            try:
                v = db.getValue(xp + path)
                return float(v) if v not in (None, '') else default
            except (LookupError, ValueError, TypeError):
                return default

        try:
            gulders = {k: _num(f'/gulders/{k}', cls._GULDERS_DEFAULTS[k]) for k in cls.GULDERS_COEFFS}
            return {
                'enabled': db.getValue(xp + '/enabled') == 'true',
                # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
                'fuel': db.getValue(xp + '/fuel') or '',
                'oxidizer': db.getValue(xp + '/oxidizer') or '',
                'equivalenceRatio': _num('/equivalenceRatio', 1.0),
                # Defaults are OpenFOAM v13 TypeNames. 'algebraic'/'fixed' were
                # v8 XiModel names that v13 cannot construct. Legacy values are
                # translated on the way out so the dialog shows the name that
                # will actually be written, not one the solver would reject.
                'xiModel': cls._xiModel(db, xp, '/xiModel'),
                'suModel': cls._suModel(db, xp),
                'xiEqModel': cls._xiEqModel(db, xp),
                'flameSpeedCorrelation': LEGACY_FLAME_SPEEDS.get(
                    db.getValue(xp + '/flameSpeedCorrelation') or 'constant',
                    db.getValue(xp + '/flameSpeedCorrelation') or 'constant'),
                'sigmaExt': _num('/sigmaExt', 100.0),
                # FA-A09-2: instability XiEq inputs (instability.C:65-66).
                'xiEqIn': _num('/xiEqIn', 2.5),
                'lambdaIn': _num('/lambdaIn', 0.05),
                # GG-213 / T9-R2 B: flameWrinkling profile model (absent = not chosen; v13 has no default).
                'xiProfileModel': cls._optional(db, xp + '/xiProfileModel', ''),
                'xiGModel': cls._optional(db, xp + '/xiGModel', 'KTS'),
                'geta': _num('/geta', 0.28),
                'gin': _num('/gin', 1.0),
                'xiEqCoeff': _num('/xiEqCoeff', 0.62),
                'raviPetersenCoeffs': cls._optional(db, xp + '/raviPetersenCoeffs', ''),
                'xiCoeff': _num('/xiCoeff', 0.62),
                'xiShapeCoeff': _num('/xiShapeCoeff', 1.0),
                'uPrimeCoeff': _num('/uPrimeCoeff', 1.0),
                'constantSu': _num('/constantSu', 0.4),
                'gulders': gulders,
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"PremixedXiParams lookup failed: {e}")
            return {
                'enabled': False,
                # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
                'fuel': '',
                'oxidizer': '',
                'equivalenceRatio': 1.0,
                'xiModel': 'equilibrium',
                'suModel': 'unstrained',
                'xiEqModel': 'constant',
                'flameSpeedCorrelation': 'constant',
                'sigmaExt': 100.0,
                'xiEqIn': 2.5,
                'lambdaIn': 0.05,
                'xiProfileModel': '',
                'xiGModel': 'KTS',
                'geta': 0.28,
                'gin': 1.0,
                'xiEqCoeff': 0.62,
                'raviPetersenCoeffs': '',
                'xiCoeff': 0.62,
                'xiShapeCoeff': 1.0,
                'uPrimeCoeff': 1.0,
                'constantSu': 0.4,
                'gulders': dict(cls._GULDERS_DEFAULTS),
            }

    @staticmethod
    def _setOptionalLeaf(db, xp, tag, text, seq, fallbackPreds):
        """Set an optional leaf, creating it at its xs:sequence position."""
        leaf = xp + '/' + tag
        if db.exists(leaf):
            db.setValue(leaf, text)
            return
        from lxml import etree
        el = etree.Element('{https://foamflow.org}' + tag)
        el.text = text
        for prev in tuple(reversed(seq[:seq.index(tag)])) + tuple(fallbackPreds):
            if db.exists(xp + '/' + prev):
                db.getElement(xp + '/' + prev).addnext(el)
                return
        db.getElement(xp).insert(0, el)

    @staticmethod
    def _optional(db, xpath: str, default):
        """Read a leaf that may predate the project's schema version."""
        try:
            v = db.getValue(xpath)
        except LookupError:
            return default
        return default if v in (None, '') else v

    @classmethod
    def _xiModel(cls, db, xp, leaf):
        value = db.getValue(xp + leaf) or 'equilibrium'
        return LEGACY_XI_MODELS.get(value, value)

    @classmethod
    def _suModel(cls, db, xp):
        """The SuModel name, translating a pre-v53 value.

        Before v53 this leaf carried the XiEq correlation while the writer
        hard-coded 'unstrained'; see _xiEqModel for the other half.
        """
        value = db.getValue(xp + '/suModel') or 'unstrained'
        return value if value in V13_SU_MODELS else 'unstrained'

    @classmethod
    def _xiEqModel(cls, db, xp):
        value = cls._optional(db, xp + '/xiEqModel', '')
        if not value:
            # Recover it from the old suModel leaf, so an unmigrated project
            # keeps the correlation the user actually chose.
            legacy = db.getValue(xp + '/suModel') or ''
            value = LEGACY_SU_AS_XIEQ.get(legacy, 'constant')
        return LEGACY_FLAME_SPEEDS.get(value, value)

    @classmethod
    def setPremixedXiParams(cls, params: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setPremixedXiParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.PREMIXED_XI_XPATH
        if 'enabled' in params:
            db.setValue(xp + '/enabled', 'true' if params['enabled'] else 'false')
        # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
        #
        if 'fuel' in params:
            db.setValue(xp + '/fuel', params['fuel'])
        if 'oxidizer' in params:
            db.setValue(xp + '/oxidizer', params['oxidizer'])
        if 'equivalenceRatio' in params:
            db.setValue(xp + '/equivalenceRatio', str(params['equivalenceRatio']))
        # laminarFlameSpeedModel / flameWrinklingModel were duplicate leaves for
        # suModel / xiModel and were removed in schema v53. An out-of-tree caller
        # may still pass them; route them to the surviving leaf and say so,
        # rather than dropping the value on the floor.
        params = dict(params)
        for retired, canonical in (('laminarFlameSpeedModel', 'suModel'),
                                   ('flameWrinklingModel', 'xiModel')):
            if retired in params:
                logger.info('%s was removed in schema v53; applying it as %s',
                            retired, canonical)
                params.setdefault(canonical, params.pop(retired))
                params.pop(retired, None)
        # A pre-v53 suModel names the XiEq CORRELATION, not a SuModel -- the
        # writer used to hard-code laminarFlameSpeed model 'unstrained' whatever
        # this leaf said. Split it the same way the v52 migration does, before
        # normalising, or the correlation the caller chose is lost. The tutorial
        # authoring plans still write `suModel: Gulders` by raw xpath.
        su = params.get('suModel')
        if su is not None and su not in V13_SU_MODELS and su in LEGACY_SU_AS_XIEQ:
            if 'xiEqModel' not in params:
                logger.info("suModel %r is a pre-v53 XiEq correlation; applying "
                            "it as xiEqModel", su)
                params['xiEqModel'] = LEGACY_SU_AS_XIEQ[su]
            params['suModel'] = 'unstrained'
        # Normalise on the way in, so the stored value is one v13 can construct
        # and a get() after a set() returns what was actually persisted.
        for key, valid, legacy, fallback in (
                ('xiModel', V13_XI_MODELS, LEGACY_XI_MODELS, 'equilibrium'),
                ('suModel', V13_SU_MODELS, {}, 'unstrained'),
                ('xiEqModel', V13_XIEQ_MODELS, LEGACY_FLAME_SPEEDS, 'constant'),
                ('flameSpeedCorrelation', V13_LAMINAR_FLAME_SPEEDS,
                 LEGACY_FLAME_SPEEDS, 'constant')):
            if key in params:
                db.setValue(xp + '/' + key, normaliseTypeName(
                    params[key], valid, legacy, fallback, key))
        if 'sigmaExt' in params:
            db.setValue(xp + '/sigmaExt', str(params['sigmaExt']))
        # FA-A09-2: instability XiEq inputs, optional leaves in xs:sequence order.
        _iseq = ('flameSpeedCorrelation', 'sigmaExt', 'xiEqIn', 'lambdaIn')
        if 'xiEqIn' in params:
            cls._setOptionalLeaf(db, xp, 'xiEqIn', str(params['xiEqIn']), _iseq, ())
        if 'lambdaIn' in params:
            cls._setOptionalLeaf(db, xp, 'lambdaIn', str(params['lambdaIn']), _iseq, ())
        if 'xiProfileModel' in params:
            # GG-213: optional leaf; placed after the nearest present
            # predecessor so the xs:sequence order holds for older projects.
            leaf = xp + '/xiProfileModel'
            if db.exists(leaf):
                db.setValue(leaf, params['xiProfileModel'])
            elif params['xiProfileModel']:   # T9-R2 B: a blank (not chosen) creates no leaf
                from lxml import etree
                for prev in ('suMin', 'xiEqInstabilityInner', 'lambdaIn', 'xiEqIn',
                             'sigmaExt', 'flameSpeedCorrelation'):
                    if db.exists(xp + '/' + prev):
                        el = etree.Element('{https://foamflow.org}xiProfileModel')
                        el.text = params['xiProfileModel']
                        db.getElement(xp + '/' + prev).addnext(el)
                        break
        # MOD-028: generationRate / XiEqCoeff leaves, optional, in xs:sequence
        # order after xiProfileModel (XSD).
        _seq = ('xiProfileModel', 'xiGModel', 'geta', 'gin', 'xiEqCoeff')
        for _key in _seq[1:]:
            if _key in params:
                cls._setOptionalLeaf(db, xp, _key, str(params[_key]), _seq,
                                     ('suMin', 'xiEqInstabilityInner', 'lambdaIn',
                                      'xiEqIn', 'sigmaExt', 'flameSpeedCorrelation'))
        if 'raviPetersenCoeffs' in params:
            db.setValue(xp + '/raviPetersenCoeffs', params['raviPetersenCoeffs'])
        if 'xiCoeff' in params:
            db.setValue(xp + '/xiCoeff', str(params['xiCoeff']))
        if 'xiShapeCoeff' in params:
            db.setValue(xp + '/xiShapeCoeff', str(params['xiShapeCoeff']))
        if 'uPrimeCoeff' in params:
            db.setValue(xp + '/uPrimeCoeff', str(params['uPrimeCoeff']))
        if 'constantSu' in params:
            db.setValue(xp + '/constantSu', str(params['constantSu']))
        if 'gulders' in params:
            for k, v in params['gulders'].items():
                if k in cls.GULDERS_COEFFS:
                    db.setValue(xp + f'/gulders/{k}', str(v))

    # ── Ignition sites ──────────────────────────────────────────────────────
    # Structured list consumed by CombustionPropertiesXi._buildIgnitionSites().
    IGNITION_SITE_FIELDS = ('diameter', 'startTime', 'duration', 'strength')

    @classmethod
    def getIgnitionSites(cls, db=None) -> list:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.PREMIXED_XI_XPATH + '/ignitionSites'
        sites = []
        try:
            elements = db.getElements(xp + '/ignitionSite')
        except (LookupError, TypeError):
            return sites
        # Read children directly off the element objects. db.getValue() with a
        # positional predicate (ignitionSite[i]) is unreliable here because the
        # ignitionSites container is a skip-validation wildcard and CoreDB's
        # default-namespace find map breaks lxml positional predicates.
        for el in elements:
            try:
                sites.append({
                    'location': cls._readVector(el, 'location'),
                    'diameter': float(cls._childText(el, 'diameter')),
                    'startTime': float(cls._childText(el, 'startTime')),
                    'duration': float(cls._childText(el, 'duration')),
                    'strength': float(cls._childText(el, 'strength')),
                })
            except (LookupError, ValueError, TypeError, AttributeError) as e:
                logger.debug(f"Ignition site read failed: {e}")
        return sites

    @staticmethod
    def _childText(element, name: str):
        for child in element:
            tag = child.tag
            if isinstance(tag, str) and tag.rsplit('}', 1)[-1] == name:
                return child.text
        raise LookupError(name)

    @classmethod
    def _readVector(cls, element, name: str):
        vec_el = None
        for child in element:
            tag = child.tag
            if isinstance(tag, str) and tag.rsplit('}', 1)[-1] == name:
                vec_el = child
                break
        if vec_el is None:
            raise LookupError(name)
        return tuple(float(cls._childText(vec_el, axis)) for axis in ('x', 'y', 'z'))

    @classmethod
    def setIgnitionSites(cls, sites: list, db=None):
        if db is None:
            import warnings
            warnings.warn("setIgnitionSites without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.PREMIXED_XI_XPATH + '/ignitionSites'
        if db.exists(xp):
            db.clearElement(xp)
        else:
            db.addElementFromString(cls.PREMIXED_XI_XPATH,
                                    '<ignitionSites xmlns="https://foamflow.org"/>')
        for s in sites:
            loc = s.get('location', (0.0, 0.0, 0.0))
            lx, ly, lz = loc[0], loc[1], loc[2]
            xml = (
                '<ignitionSite xmlns="https://foamflow.org">'
                f'<location><x>{lx}</x><y>{ly}</y><z>{lz}</z></location>'
                f'<diameter>{s.get("diameter", 0.0)}</diameter>'
                f'<startTime>{s.get("startTime", 0.0)}</startTime>'
                f'<duration>{s.get("duration", 0.0)}</duration>'
                f'<strength>{s.get("strength", 0.0)}</strength>'
                '</ignitionSite>'
            )
            db.addElementFromString(xp, xml)

    # ── Mixture type / roles / stoichiometry (v44) ───────────────────────────
    @classmethod
    def getMixtureType(cls, db=None) -> str:
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.PREMIXED_XI_XPATH + '/mixtureType') or 'homogeneous'
        except LookupError:
            return 'homogeneous'

    @classmethod
    def setMixtureType(cls, mixtureType: str, db=None):
        if db is None:
            import warnings
            warnings.warn("setMixtureType without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.PREMIXED_XI_XPATH + '/mixtureType', mixtureType)

    @classmethod
    def getStoichiometricAFR(cls, db=None) -> float:
        if db is None:
            db = coredb.CoreDB()
        try:
            v = db.getValue(cls.PREMIXED_XI_XPATH + '/stoichiometricAirFuelMassRatio')
            return float(v) if v not in (None, '') else 0.0
        except (LookupError, ValueError, TypeError):
            return 0.0

    @classmethod
    def setStoichiometricAFR(cls, value, db=None):
        if db is None:
            import warnings
            warnings.warn("setStoichiometricAFR without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.PREMIXED_XI_XPATH + '/stoichiometricAirFuelMassRatio', str(value))

    @classmethod
    def getMixtureRoles(cls, db=None) -> dict:
        """Return {roleName: materialMid} for the configured mixture roles."""
        if db is None:
            db = coredb.CoreDB()
        roles = {}
        try:
            elements = db.getElements(cls.PREMIXED_XI_XPATH + '/mixtureRoles/role')
        except (LookupError, TypeError):
            return roles
        for el in elements:
            try:
                name = cls._childText(el, 'name')
                mid = cls._childText(el, 'material')
                if name:
                    roles[name] = mid or ''
            except (LookupError, AttributeError) as e:
                logger.debug(f"Mixture role read failed: {e}")
        return roles

    @classmethod
    def setMixtureRoles(cls, roles: dict, db=None):
        """Persist {roleName: materialMid}. Rebuilds the mixtureRoles container."""
        if db is None:
            import warnings
            warnings.warn("setMixtureRoles without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.PREMIXED_XI_XPATH + '/mixtureRoles'
        if db.exists(xp):
            db.clearElement(xp)
        else:
            db.addElementFromString(cls.PREMIXED_XI_XPATH,
                                    '<mixtureRoles xmlns="https://foamflow.org"/>')
        for name, mid in roles.items():
            db.addElementFromString(
                xp,
                '<role xmlns="https://foamflow.org">'
                f'<name>{name}</name><material>{mid}</material>'
                '</role>')

    @classmethod
    def getSpeciesDiffusivities(cls, db=None, region: str = None) -> dict:
        # Returns a dict of species name to diffusivity Dm
        if db is None:
            db = coredb.CoreDB()
        root = db.getRoot()
        ns = {'': 'https://foamflow.org'}
        diffs = {}
        for sp in root.findall('./models/speciesDiffusionCoefficients/species', namespaces=ns):
            name = sp.get('name')
            if name:
                diffs[name] = float(sp.get('Dm')) if (sp.get('Dm') or '').strip() else None  # owner 2026-12-08 (v13 audit 25): no invented 1e-5; Fickian.C:176-193 reads Dm, no default
        return diffs

    @classmethod
    def setSpeciesDiffusivities(cls, diffs: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setSpeciesDiffusivities without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        if not db.exists('/models/speciesDiffusionCoefficients'):
            db.addElementFromString('/models', '<speciesDiffusionCoefficients xmlns="https://foamflow.org"/>')
        else:
            db.clearElement('/models/speciesDiffusionCoefficients')
        for name, dm in diffs.items():
            db.addElementFromString('/models/speciesDiffusionCoefficients', f'<species name="{name}"' + ('' if dm is None or str(dm).strip() == '' else f' Dm="{dm}"') + ' DT="0.0" xmlns="https://foamflow.org"/>')  # audit 25: an empty Dm is left out

    @classmethod
    def getThermalDiffusivities(cls, db=None, region: str = None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        root = db.getRoot()
        ns = {'': 'https://foamflow.org'}
        diffs = {}
        for sp in root.findall('./models/speciesDiffusionCoefficients/species', namespaces=ns):
            name = sp.get('name')
            if name:
                diffs[name] = float(sp.get('DT', '0.0'))
        return diffs

    @classmethod
    def setThermalDiffusivities(cls, diffs: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setThermalDiffusivities without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        if not db.exists('/models/speciesDiffusionCoefficients'):
            db.addElementFromString('/models', '<speciesDiffusionCoefficients xmlns="https://foamflow.org"/>')
        for name, dt in diffs.items():
            sp_path = f"/models/speciesDiffusionCoefficients/species[@name='{name}']"
            if not db.exists(sp_path):
                db.addElementFromString('/models/speciesDiffusionCoefficients', f'<species name="{name}" Dm="1e-5" DT="{dt}" xmlns="https://foamflow.org"/>')
            else:
                db.setAttribute(sp_path, 'DT', str(dt))

    EXTERNAL_DATA_XPATH = '/models/chemistry/externalDataFiles'

    KNOWN_DATA_FILE_ROLES = {
        'reactions': 'reactions',
        'thermoData': 'thermo.compressibleGas',
    }

    @classmethod
    def getExternalDataFiles(cls, db=None) -> dict:
        """Return {role: {'src': path, 'target': filename}} for configured external data files."""
        if db is None:
            db = coredb.CoreDB()
        result = {}
        try:
            root = db.getRoot()
            ns = {'': 'https://foamflow.org'}
            container = root.find('.//models/chemistry/externalDataFiles', namespaces=ns)
            if container is not None:
                for f in container.findall('file', namespaces=ns):
                    role = f.get('role', '')
                    src = f.get('src', '')
                    target = f.get('target', '') or cls.KNOWN_DATA_FILE_ROLES.get(role, role)
                    if role and src:
                        result[role] = {'src': src, 'target': target}
        except (LookupError, AttributeError) as e:
            logger.debug(f"ExternalDataFiles lookup failed: {e}")
        return result

    @classmethod
    def setExternalDataFile(cls, role: str, src: str, target: str = '', db=None):
        if db is None:
            db = coredb.CoreDB()
        if not target:
            target = cls.KNOWN_DATA_FILE_ROLES.get(role, role)
        xpath = cls.EXTERNAL_DATA_XPATH
        if not db.exists(xpath):
            db.addElementFromString('/models/chemistry',
                                    '<externalDataFiles xmlns="https://foamflow.org"/>')
        ns = {'': 'https://foamflow.org'}
        root = db.getRoot()
        container = root.find('.//models/chemistry/externalDataFiles', namespaces=ns)
        existing = None
        for f in container.findall('file', namespaces=ns):
            if f.get('role') == role:
                existing = f
                break
        if existing is not None:
            existing.set('src', src)
            existing.set('target', target)
        else:
            # P2-02 (AJ AT): an element builder escapes '&', '<' and quotes in a
            # path; the formatted string raised an XML syntax error for them.
            from foamflow.coredb.libdb import E
            db.addElement(xpath, E.file(role=role, src=src, target=target))

    @classmethod
    def removeExternalDataFile(cls, role: str, db=None):
        if db is None:
            db = coredb.CoreDB()
        ns = {'': 'https://foamflow.org'}
        root = db.getRoot()
        container = root.find('.//models/chemistry/externalDataFiles', namespaces=ns)
        if container is not None:
            for f in list(container.findall('file', namespaces=ns)):
                if f.get('role') == role:
                    container.remove(f)

    @classmethod
    def getBinaryPairDiffusivities(cls, db=None, region: str = None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        root = db.getRoot()
        ns = {'': 'https://foamflow.org'}
        pairs = {}
        for p in root.findall('./models/binaryDiffusionCoefficients/pair', namespaces=ns):
            a = p.get('a')
            b = p.get('b')
            if a and b:
                pairs[f"{a}-{b}"] = float(p.get('D', '1e-5'))
        return pairs

    @classmethod
    def setBinaryPairDiffusivities(cls, pairs: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setBinaryPairDiffusivities without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        if not db.exists('/models/binaryDiffusionCoefficients'):
            db.addElementFromString('/models', '<binaryDiffusionCoefficients xmlns="https://foamflow.org"/>')
        else:
            db.clearElement('/models/binaryDiffusionCoefficients')
        for pair_str, d in pairs.items():
            parts = pair_str.split('-')
            if len(parts) == 2:
                db.addElementFromString('/models/binaryDiffusionCoefficients', f'<pair a="{parts[0]}" b="{parts[1]}" D="{d}" xmlns="https://foamflow.org"/>')

    @classmethod
    def getMissingBinaryPairs(cls, species: list, db=None) -> list:
        """Return unordered species pairs that have no binaryDiffusionCoefficients entry.

        Maxwell-Stefan transport requires a diffusivity for every unordered pair
        of species; this surfaces the gaps for GUI validation / auto-generation.
        """
        existing = cls.getBinaryPairDiffusivities(db=db)
        have = set()
        for key in existing:
            parts = key.split('-')
            if len(parts) == 2:
                have.add(frozenset(parts))
        missing = []
        for i in range(len(species)):
            for j in range(i, len(species)):  # FA-RD-14: j >= i, self pairs too (MaxwellStefan.C:413-447)
                if frozenset((species[i], species[j])) not in have:
                    missing.append((species[i], species[j]))
        return missing

    REACTION_MECHANISM_XPATH = '/models/chemistry/reactionMechanism'
    CHEMKIN_XPATH = '/models/chemistry/reactionMechanism/chemkin'

    @classmethod
    def getChemkinParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.CHEMKIN_XPATH

        def _val(sub, default=''):
            try:
                v = db.getValue(xp + sub)
                return v if v is not None else default
            except (LookupError, ValueError, TypeError):
                return default

        return {
            'chemFile': _val('/chemFile'),
            'thermoFile': _val('/thermoFile'),
            'transportFile': _val('/transportFile'),
            'generatedReactionsTarget': _val('/generatedReactionsTarget', 'reactions'),
            'generatedThermoTarget': _val('/generatedThermoTarget', 'speciesThermo'),
            'convertOnGenerate': _val('/convertOnGenerate', 'true') == 'true',
        }

    @classmethod
    def setChemkinParams(cls, params: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setChemkinParams without explicit db is deprecated",
                          DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.CHEMKIN_XPATH
        if not db.exists(xp):
            db.addElementFromString(
                cls.REACTION_MECHANISM_XPATH,
                '<chemkin xmlns="https://foamflow.org">'
                '<chemFile></chemFile><thermoFile></thermoFile>'
                '<transportFile></transportFile>'
                '<generatedReactionsTarget>reactions</generatedReactionsTarget>'
                '<generatedThermoTarget>speciesThermo</generatedThermoTarget>'
                '<convertOnGenerate>true</convertOnGenerate>'
                '</chemkin>')
        str_keys = ('chemFile', 'thermoFile', 'transportFile',
                    'generatedReactionsTarget', 'generatedThermoTarget')
        for k in str_keys:
            if k in params:
                db.setValue(f'{xp}/{k}', params[k])
        if 'convertOnGenerate' in params:
            db.setValue(f'{xp}/convertOnGenerate',
                        'true' if params['convertOnGenerate'] else 'false')

    @classmethod
    def getReactionMechanismParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.REACTION_MECHANISM_XPATH
        try:
            return {
                'mode': db.getValue(xp + '/mode') or 'none',
                'targetFile': db.getValue(xp + '/targetFile') or 'reactions',
                'singleReactionEquation': db.getValue(xp + '/singleReactionEquation') or '',
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"ReactionMechanismParams lookup failed: {e}")
            return {
                'mode': 'none',
                'targetFile': 'reactions',
                'singleReactionEquation': '',
            }

    @classmethod
    def setReactionMechanismParams(cls, params: dict, db=None):
        if db is None:
            import warnings
            warnings.warn("setReactionMechanismParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.REACTION_MECHANISM_XPATH
        if 'mode' in params:
            db.setValue(xp + '/mode', params['mode'])
        if 'targetFile' in params:
            db.setValue(xp + '/targetFile', params['targetFile'])
        if 'singleReactionEquation' in params:
            db.setValue(xp + '/singleReactionEquation', params['singleReactionEquation'])

    # ── Inline reaction list (C4) ─────────────────────────────────────────────
    REACTION_FIELDS = ('type', 'equation', 'A', 'beta', 'Ta')

    @classmethod
    def getReactionList(cls, db=None) -> list:
        """Return the inline Arrhenius reaction rows under reactionMechanism/reactions."""
        if db is None:
            db = coredb.CoreDB()
        xp = cls.REACTION_MECHANISM_XPATH + '/reactions'
        reactions = []
        try:
            elements = db.getElements(xp + '/reaction')
        except (LookupError, TypeError):
            return reactions
        for el in elements:
            try:
                reactions.append({
                    'id': el.get('id', ''),
                    'enabled': el.get('enabled', 'true') != 'false',
                    'type': cls._childText(el, 'type'),
                    'equation': cls._childText(el, 'equation'),
                    'A': float(cls._childText(el, 'A')),
                    'beta': float(cls._childText(el, 'beta')),
                    'Ta': float(cls._childText(el, 'Ta')),
                    # LWB-135: irreversiblePhaseSurfaceArrhenius reads `phase`.
                    'phase': el.get('phase', ''),
                    # GG-512..535: optional rate temperature limits.
                    **{k: (float(cls._childText(el, k)) if el.find(
                        f'{{https://foamflow.org}}{k}') is not None else None)
                       for k in ('Tlow', 'Thigh')},
                    'rate': _rate_from(cls, el),  # GAP-V10-3
                })
            except (LookupError, ValueError, TypeError, AttributeError) as e:
                logger.debug(f"Reaction row read failed: {e}")
        return reactions

    @classmethod
    def setReactionList(cls, reactions: list, db=None):
        """Replace the inline reaction list. Each item: type/equation/A/beta/Ta(/enabled)."""
        if db is None:
            import warnings
            warnings.warn("setReactionList without explicit db is deprecated",
                          DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.REACTION_MECHANISM_XPATH + '/reactions'
        if db.exists(xp):
            db.clearElement(xp)
        else:
            db.addElementFromString(cls.REACTION_MECHANISM_XPATH,
                                    '<reactions xmlns="https://foamflow.org"/>')
        for i, r in enumerate(reactions, start=1):

            def _esc(s):
                return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))

            rid = r.get('id') or f'reaction{i}'
            enabled = 'false' if r.get('enabled') is False else 'true'
            _ph = str(r.get('phase') or '').strip()
            phase_attr = f' phase="{_esc(_ph)}"' if _ph else ''  # LWB-135
            xml = (
                f'<reaction id="{_esc(rid)}" enabled="{enabled}"{phase_attr} xmlns="https://foamflow.org">'
                f'<type>{_esc(r.get("type", "irreversibleArrhenius"))}</type>'
                f'<equation>{_esc(r.get("equation", ""))}</equation>'
                f'<A>{float(r.get("A", 0.0))}</A>'
                f'<beta>{float(r.get("beta", 0.0))}</beta>'
                f'<Ta>{float(r.get("Ta", 0.0))}</Ta>'
                + ''.join(f'<{k}>{float(r[k])}</{k}>' for k in ('Tlow', 'Thigh')
                          if r.get(k) not in (None, ''))  # GG-512..535
                + ''.join(f'<{k}>{_esc(v)}</{k}>' for k, v in _rate_leaves(r))  # GAP-V10-3
                + '</reaction>'
            )
            db.addElementFromString(xp, xml)

    @classmethod
    def diffusivityTableKind(cls, params: dict) -> str:
        """Which diffusivity table the explicit dictionary will actually read.

        'Dm' for the per-species mixture-averaged table, 'D' for the binary
        pair table, 'none' for a model that reads neither.

        FF-0140. The dialog shapes its table from this, both copies of the
        Maxwell-Stefan check decide what to demand from this, and it mirrors
        `ThermophysicalTransport.build`'s explicit branch term for term -- so
        the control the user sets and the keyword the case receives are one
        quantity rather than two that can disagree in silence.

        The transport MODE is deliberately not a term here. FF-0063 gates on
        the mode separately and greys the whole group under `openfoamDefault`;
        the table still has to display what is stored while it is greyed.
        """
        model = params.get('thermophysicalTransportModel')
        model = model or 'unityLewisEddyDiffusivity'
        if model in MIXTURE_AVERAGED_TRANSPORT_MODELS:
            # The Fickian block emits `Dm` under mixtureDiffusionCoefficients
            # and the binary-pair `D` without it. The checkbox is part of the
            # decision, which is why this takes the whole params bag.
            mixture = params.get('mixtureDiffusionCoefficients', True)
            return 'Dm' if mixture else 'D'
        if model == 'MaxwellStefanFourier':  # integ b0: FF-0145 writes no D
            return 'D'  # for nonUnityLewisEddyDiffusivity (0dc93547)
        return 'none'

    @classmethod
    def diffusionModelFor(cls, model: str) -> str:
        """The two-valued `diffusionModel` family a transport model belongs to.

        FF-0140. The leaf stays -- the writer's non-explicit branch reads it
        and two suites pin that branch -- but it is DERIVED from the model the
        user actually sets instead of being a second thing to set and so a
        second thing to be wrong.
        """
        return ('MaxwellStefanFourier' if model in BINARY_PAIR_TRANSPORT_MODELS
                else 'FickianFourier')

    @classmethod
    def balancingSpecieName(cls, mixture: str = None, db=None) -> str:
        """The name of the specie v13 does NOT solve, but obtains by
        subtraction.

        FF-0098. There were two of these. `constant/physicalProperties` takes
        its `inertSpecie` keyword from `material/mixture/primarySpecie`
        (thermophysical_properties.py:251, through `getOpenfoamName`), while
        the
        writer that decides which specie field gets `calculated` patches read
        `speciesTransport/defaultSpecies` -- a separate string, set by a
        separate control in a separate dialog. Change the primary specie and
        the
        keyword moved while `0/` did not, so the newly-solved specie kept
        `calculated` patches and v13 stopped assembling its matrix:

            cannot be called for a calculatedFvPatchField on patch base of
            field N2 ... From function
            calculatedFvPatchField<Type>::gradientInternalCoeffs()

        while the newly-inert specie kept its solved patches and was quietly
        overwritten by subtraction, which announces nothing at all.

        Same remedy as `diffusionModelFor` above (FF-0140), for the same
        reason: the leaf stays -- the validator and the dialog read it -- but
        it
        is DERIVED from the thing the user actually sets, so it cannot be a
        second thing to be wrong. `defaultSpeciesCalculated` is untouched and
        remains the per-case choice it was measured to be: WHETHER the
        balancing specie is written calculated, not WHICH specie it is.
        """
        from foamflow.coredb.material_db import MaterialDB
        if db is None:
            db = coredb.CoreDB()
        xp = cls.SPECIES_TRANSPORT_XPATH
        try:
            if not mixture:
                mixture = db.getValue(xp + '/mixtureMaterial') or ''
            if mixture:
                primary = MaterialDB.getPrimarySpecie(mixture)
                if primary:
                    # FA-A45-3: named as the species list names it (getSpecies),
                    # which every species writer uses (multicomponentThermo.C:89).
                    name = MaterialDB.getSpecies(mixture).get(primary)
                    if name:
                        return name
        except (LookupError, ValueError, TypeError, AttributeError):
            pass
        # Fallback to the stored leaf: projects that predate the mixture being
        # resolvable here, and the transitional case where no primary specie is
        # set yet, keep whatever they had rather than losing the answer.
        try:
            return db.getValue(xp + '/defaultSpecies') or ''
        except (LookupError, ValueError, TypeError, AttributeError):
            return ''


# FF-0140. `constant/thermophysicalTransport`'s explicit block reads exactly
# one of two diffusivity tables, and which one is decided by the model name it
# writes as `model` -- /models/speciesTransport/thermophysicalTransportModel.
# The dialog used to shape its table from a SECOND control, `diffusionModel`,
# which the explicit branch of the writer assigned and never read, so the
# dialog could ask for one table while the case received the other, with no
# message on either side. These two tuples are that branch's own if/elif,
# named once so the GUI, the pre-launch lint and the writer cannot disagree.
# They sit after the class so that no line cited above them moves; the
# classmethods resolve them at call time.
MIXTURE_AVERAGED_TRANSPORT_MODELS = ('FickianFourier',
                                     'FickianEddyDiffusivity')
BINARY_PAIR_TRANSPORT_MODELS = ('MaxwellStefanFourier',
                                'nonUnityLewisEddyDiffusivity')


# FF-0087 (re-landed from e9044cce, b25-salvage): appended after the class so
# that no line cited above moves; thermophysicalSimulationType resolves at call time.
# FF-0087. `constant/thermophysicalTransport` does not hold ONE runtime
# selection table. It holds three, and which one v13 consults is decided by
# `simulationType` -- read from the momentumTransport dictionary and not from
# this file (ThermophysicalTransportModel.C:61). Each regime's wrapper then
# resolves `model` in a table registered for that regime alone
# (fluidMulticomponentThermophysicalTransportModels.C:43-83). A miss is
# `FatalError ... Unknown <regime> thermophysical transport model`, and the
# wrapper's fallback to `unityLewisFourier` applies only when the file is
# ABSENT -- writing it is what removes the safety net, so a name from the
# wrong table stops the run rather than being quietly corrected.
#
# Transcribed from that registration file, and re-read there by
# `tests/test_the_model_that_belongs_to_another_simulation_type.py` rather
# than trusted from here.
THERMOPHYSICAL_TRANSPORT_MODELS = {
    'laminar': ('Fourier', 'unityLewisFourier', 'FickianFourier',
                'MaxwellStefanFourier'),
    'RAS': ('eddyDiffusivity', 'unityLewisEddyDiffusivity',
            'nonUnityLewisEddyDiffusivity', 'FickianEddyDiffusivity'),
    'LES': ('eddyDiffusivity', 'unityLewisEddyDiffusivity',
            'nonUnityLewisEddyDiffusivity'),
}

# `Fourier` and `eddyDiffusivity` are each table's single-component member.
# They are registered, so they belong in the table above -- the writer's own
# non-multicomponent branch emits them -- but a mixture region that selects
# one dies at construction with "eddyDiffusivity supports single component
# systems only", so they are never OFFERED on the species page.
SINGLE_COMPONENT_TRANSPORT_MODELS = ('Fourier', 'eddyDiffusivity')

MULTICOMPONENT_TRANSPORT_MODELS = {
    regime: tuple(m for m in models
                  if m not in SINGLE_COMPONENT_TRANSPORT_MODELS)
    for regime, models in THERMOPHYSICAL_TRANSPORT_MODELS.items()
}

# Display order for the "Explicit Model" combo: every multicomponent model in
# a fixed order, laminar family first. The combo shows all of them so that a
# stored choice belonging to another regime stays VISIBLE and is refused by
# name, rather than being silently replaced by whatever sits at index 0; the
# ones the current regime does not register are shown disabled.
ALL_MULTICOMPONENT_TRANSPORT_MODELS = (
    'unityLewisFourier', 'FickianFourier', 'MaxwellStefanFourier',
    'unityLewisEddyDiffusivity', 'nonUnityLewisEddyDiffusivity',
    'FickianEddyDiffusivity',
)


def thermophysicalSimulationType(turbulenceModel) -> str:
    """Which of the three transport tables v13 will consult.

    FF-0087. The turbulence model is taken as an ARGUMENT rather than read
    from the database, because the writer decides one region at a time and a
    film region is laminar whatever the turbulence page says. One mapping, so
    that the combo which offers a model, the check which validates it and the
    writer which emits it cannot disagree about the table the name has to come
    from.
    """
    from foamflow.coredb.turbulence_model_db import TurbulenceModel
    if turbulenceModel in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
        return 'laminar'
    if turbulenceModel in (TurbulenceModel.DES, TurbulenceModel.LES):
        return 'LES'
    return 'RAS'


def _rate_leaves(r):
    """GAP-V10-3: the row's stored rate coefficients, in schema order (reaction_rates.RATE_KEYS)."""
    from foamflow.openfoam.v13.reaction_rates import RATE_KEYS
    rate = r.get('rate') or {}
    return [(k, str(rate[k]).strip()) for k in RATE_KEYS if str(rate.get(k, '')).strip()]


def _rate_from(cls, el):
    from foamflow.openfoam.v13.reaction_rates import RATE_KEYS
    return {k: cls._childText(el, k) for k in RATE_KEYS
            if el.find(f'{{https://foamflow.org}}{k}') is not None}


# T9-P2 (owner, 2026-11-24): the species mixture as one getter, so a writer asks for it instead of reading the
# speciesTransport leaf itself (T9 guard C2, D1). '' when none is set or the store cannot answer.
def _getMixtureMaterial(cls, db=None) -> str:
    try:
        return str((cls.getSpeciesTransportParams(db) or {}).get('mixtureMaterial') or '')
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''


SpeciesCombustionModelDB.getMixtureMaterial = classmethod(_getMixtureMaterial)


# GW.6 C1 DF-06 (2026-12-07, module tail so no register-cited line moves): maxChemicalTimeStep is absent
# until a value is given (v13 basicChemistryModel.C:69, default great).
def _gw6AddAfter(db, anchor, tag, text):
    from lxml import etree
    db.getElement(anchor).addnext(etree.fromstring(f'<{tag} xmlns="https://foamflow.org">{text}</{tag}>'))


def _gw6EnsureMaxStep(db, xp):
    if not db.exists(xp + '/maxChemicalTimeStep'):
        _gw6AddAfter(db, xp + '/initialChemicalTimeStep', 'maxChemicalTimeStep', '0')


def _setCTauChem(db, xp, params):
    """GW.7 PF-36: the EulerImplicit coefficient v13 reads with no default (EulerImplicit.C:39-42). The leaf is
    added only for a value other than the start value 1; the schema places it."""
    if params.get('cTauChem') is None:
        return
    text, leaf = str(params['cTauChem']).strip(), xp + '/cTauChem'
    if db.exists(leaf):
        if text:
            db.setValue(leaf, text)
        else:
            db.removeElement(leaf)
    elif text not in ('', '1'):
        db.addElementFromString(xp, f'<cTauChem xmlns="https://foamflow.org">{text}</cTauChem>')


# FF-0987 (2026-12-13; module tail): an attached data file inside the project folder is stored relative to it.
# A full path tied the project to the PC that attached it: test_156_aachenBomb, re-saved by a replay on a remote PC,
# stored C:/FoamFlowRemote/rp/.../chemkin_converted/reactions.converted, and every other PC refused to write the case
# (MissingAttachmentError). A file outside the project keeps its full path.
from pathlib import Path  # noqa: E402 -- FF-0987 tail


def _projectRootForAttachments():
    try:
        from foamflow.openfoam.constant.external_attachments import project_root
        return project_root()
    except Exception:  # noqa: BLE001 -- no open case: paths are kept as given
        return None


def attachmentSourceAsStored(src: str) -> str:
    """`src` relative to the project folder (with '/') when the file lies inside it, else unchanged."""
    import os
    root = _projectRootForAttachments()
    if root is None or not src or not os.path.isabs(src):
        return src
    try:
        rel = Path(os.path.abspath(src)).relative_to(Path(os.path.abspath(root)))
    except ValueError:
        return src
    return rel.as_posix()


def attachmentSourceAsRead(src: str) -> str:
    """The full path of a stored source: a relative one is read against the project folder."""
    import os
    if not src or os.path.isabs(src):
        return src
    root = _projectRootForAttachments()
    return str(Path(root) / src) if root is not None else src


_getExternalDataFilesStored = SpeciesCombustionModelDB.getExternalDataFiles.__func__
_setExternalDataFileGiven = SpeciesCombustionModelDB.setExternalDataFile.__func__


def _getExternalDataFilesResolved(cls, db=None) -> dict:
    files = _getExternalDataFilesStored(cls, db)
    for info in files.values():
        info['src'] = attachmentSourceAsRead(info['src'])
    return files


def _setExternalDataFileRelative(cls, role: str, src: str, target: str = '', db=None):
    return _setExternalDataFileGiven(cls, role, attachmentSourceAsStored(src), target, db)


SpeciesCombustionModelDB.getExternalDataFiles = classmethod(_getExternalDataFilesResolved)
SpeciesCombustionModelDB.setExternalDataFile = classmethod(_setExternalDataFileRelative)
