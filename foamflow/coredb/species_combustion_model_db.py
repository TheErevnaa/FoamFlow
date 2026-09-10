import logging
from foamflow.coredb import coredb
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
    def getSelectedSpeciesModelRef(cls, db=None) -> str:
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.WORKFLOW_XPATH + '/selectedSpeciesModelRef') or ''
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"SelectedSpeciesModelRef lookup failed: {e}")
            return ''

    @classmethod
    def setSelectedSpeciesModelRef(cls, ref: str, db=None):
        if db is None:
            import warnings
            warnings.warn("setSelectedSpeciesModelRef without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.WORKFLOW_XPATH + '/selectedSpeciesModelRef', ref)

    @classmethod
    def getSelectedCombustionModelRef(cls, db=None) -> str:
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.WORKFLOW_XPATH + '/selectedCombustionModelRef') or ''
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"SelectedCombustionModelRef lookup failed: {e}")
            return ''

    @classmethod
    def setSelectedCombustionModelRef(cls, ref: str, db=None):
        if db is None:
            import warnings
            warnings.warn("setSelectedCombustionModelRef without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.WORKFLOW_XPATH + '/selectedCombustionModelRef', ref)

    @classmethod
    def getSpeciesTransportParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.SPECIES_TRANSPORT_XPATH
        try:
            return {
                'enabled': db.getValue(xp + '/enabled') == 'true',
                'mixtureMaterial': db.getValue(xp + '/mixtureMaterial') or '',
                'fieldNaming': db.getValue(xp + '/fieldNaming') or 'Y.<species>',
                'defaultSpecies': db.getValue(xp + '/defaultSpecies') or '',
                'defaultSpeciesCalculated': (db.exists(xp + '/defaultSpeciesCalculated')
                                            and db.getValue(xp + '/defaultSpeciesCalculated') == 'true'),
                'compositionInputMode': db.getValue(xp + '/compositionInputMode') or 'massFraction',
                'normalizeFractions': db.getValue(xp + '/normalizeFractions') == 'true',
                'diffusionModel': db.getValue(xp + '/diffusionModel') or 'FickianFourier',
                'mixtureDiffusionCoefficients': db.getValue(xp + '/mixtureDiffusionCoefficients') == 'true',
                'thermalDiffusion': db.getValue(xp + '/thermalDiffusion') == 'true',
                'turbulentSchmidtNumber': float(db.getValue(xp + '/turbulentSchmidtNumber') or 0.7),
                'thermophysicalTransportMode': db.getValue(xp + '/thermophysicalTransportMode') or 'openfoamDefault',
                'thermophysicalTransportModel': db.getValue(xp + '/thermophysicalTransportModel') or 'unityLewisEddyDiffusivity',
                'Prt': float(db.getValue(xp + '/Prt') or 0.85),
                'Sct': float(db.getValue(xp + '/Sct') or 0.7),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"SpeciesTransportParams lookup failed: {e}")
            return {
                'enabled': False,
                'mixtureMaterial': '',
                'fieldNaming': 'Y.<species>',
                'defaultSpecies': '',
                'defaultSpeciesCalculated': False,
                'compositionInputMode': 'massFraction',
                'normalizeFractions': True,
                'diffusionModel': 'FickianFourier',
                'mixtureDiffusionCoefficients': True,
                'thermalDiffusion': False,
                'turbulentSchmidtNumber': 0.7,
                'thermophysicalTransportMode': 'openfoamDefault',
                'thermophysicalTransportModel': 'unityLewisEddyDiffusivity',
                'Prt': 0.85,
                'Sct': 0.7,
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
        if 'fieldNaming' in params:
            db.setValue(xp + '/fieldNaming', params['fieldNaming'])
        if 'defaultSpecies' in params:
            db.setValue(xp + '/defaultSpecies', params['defaultSpecies'] or '')
        if 'defaultSpeciesCalculated' in params:
            db.setValue(xp + '/defaultSpeciesCalculated',
                        'true' if params['defaultSpeciesCalculated'] else 'false')
        if 'compositionInputMode' in params:
            db.setValue(xp + '/compositionInputMode', params['compositionInputMode'])
        if 'normalizeFractions' in params:
            db.setValue(xp + '/normalizeFractions', 'true' if params['normalizeFractions'] else 'false')
        if 'diffusionModel' in params:
            db.setValue(xp + '/diffusionModel', params['diffusionModel'])
        if 'mixtureDiffusionCoefficients' in params:
            db.setValue(xp + '/mixtureDiffusionCoefficients', 'true' if params['mixtureDiffusionCoefficients'] else 'false')
        if 'thermalDiffusion' in params:
            db.setValue(xp + '/thermalDiffusion', 'true' if params['thermalDiffusion'] else 'false')
        if 'turbulentSchmidtNumber' in params:
            db.setValue(xp + '/turbulentSchmidtNumber', str(params['turbulentSchmidtNumber']))
        if 'thermophysicalTransportMode' in params:
            db.setValue(xp + '/thermophysicalTransportMode', params['thermophysicalTransportMode'])
        if 'thermophysicalTransportModel' in params:
            db.setValue(xp + '/thermophysicalTransportModel', params['thermophysicalTransportModel'])
        if 'Prt' in params:
            db.setValue(xp + '/Prt', str(params['Prt']))
        if 'Sct' in params:
            db.setValue(xp + '/Sct', str(params['Sct']))

    @classmethod
    def getChemistryParams(cls, db=None) -> dict:
        if db is None:
            db = coredb.CoreDB()
        xp = cls.CHEMISTRY_XPATH
        legacy_xp = '/models/combustionModels/chemistry'
        try:
            enabled_val = db.getValue(xp + '/enabled')
            if enabled_val is not None:
                enabled = enabled_val == 'true'
            else:
                legacy_enabled = db.getValue(legacy_xp + '/enabled')
                enabled = legacy_enabled in ('on', 'true')

            solver = db.getValue(xp + '/solver')
            if solver is None:
                legacy_solver = db.getValue(legacy_xp + '/solver')
                solver = legacy_solver or 'ode'

            method = db.getValue(xp + '/method')
            if method is None:
                legacy_method = db.getValue(legacy_xp + '/method')
                if legacy_method:
                    method = 'chemistryModel' if legacy_method == 'standard' else legacy_method
                else:
                    method = 'chemistryModel'

            initial_dt_val = db.getValue(xp + '/initialChemicalTimeStep')
            if initial_dt_val is None:
                legacy_dt = db.getValue(legacy_xp + '/initialChemicalTimeStep')
                initial_dt_val = legacy_dt or '1e-7'

            params = {
                'enabled': enabled,
                'solver': solver,
                'method': method,
                'initialChemicalTimeStep': float(initial_dt_val),
                'maxChemicalTimeStep': float(db.getValue(xp + '/maxChemicalTimeStep') or 1e-4),
                'log': db.getValue(xp + '/log') == 'true',
                'cpuLoad': db.getValue(xp + '/cpuLoad') == 'true',
                'jacobian': db.getValue(xp + '/jacobian') or 'fast',
            }
            # Optional ODE integrator selection (v46+ schema): stiff mechanisms
            # (GRI/n-heptane) need seulex; chemistry_properties falls back to
            # its own defaults when these are absent.
            for key, xpname in (('odeSolver', 'odeSolver'),
                                ('odeAbsTol', 'odeAbsTol'),
                                ('odeRelTol', 'odeRelTol')):
                try:
                    v = db.getValue(xp + '/' + xpname)
                except (LookupError, ValueError, TypeError):
                    v = None
                if v:
                    params[key] = v
            return params
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"ChemistryParams lookup failed: {e}")
            return {
                'enabled': False,
                'solver': 'ode',
                'method': 'chemistryModel',
                'initialChemicalTimeStep': 1e-7,
                'maxChemicalTimeStep': 1e-4,
                'log': False,
                'cpuLoad': False,
                'jacobian': 'fast'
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
            db.setValue(xp + '/maxChemicalTimeStep', str(params['maxChemicalTimeStep']))
        if 'log' in params:
            db.setValue(xp + '/log', 'true' if params['log'] else 'false')
        if 'cpuLoad' in params:
            db.setValue(xp + '/cpuLoad', 'true' if params['cpuLoad'] else 'false')
        if 'jacobian' in params:
            db.setValue(xp + '/jacobian', params['jacobian'])
        # Optional ODE integrator overrides (v46+): create-on-write since the
        # elements are minOccurs=0 on older configs.
        for key in ('odeSolver', 'odeAbsTol', 'odeRelTol'):
            if key in params and params[key] not in (None, ''):
                if not db.exists(xp + '/' + key):
                    db.addElementFromString(
                        xp, f'<{key} xmlns="https://foamflow.org"/>')
                db.setValue(xp + '/' + key, str(params[key]))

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
                'xiProfile': db.getValue(xp + '/xiProfile') or 'standard',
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
                'raviPetersenCoeffs': cls._optional(db, xp + '/raviPetersenCoeffs', ''),
                'xiCoeff': _num('/xiCoeff', 0.62),
                'xiShapeCoeff': _num('/xiShapeCoeff', 1.0),
                'uPrimeCoeff': _num('/uPrimeCoeff', 1.0),
                'constantSu': _num('/constantSu', 0.4),
                'gulders': gulders,
                'fields': {
                    'b': db.getValue(xp + '/fields/b') == 'true',
                    'ft': db.getValue(xp + '/fields/ft') == 'true',
                    'fu': db.getValue(xp + '/fields/fu') == 'true',
                    'egr': db.getValue(xp + '/fields/egr') == 'true',
                    'Xi': db.getValue(xp + '/fields/Xi') == 'true',
                    'Su': db.getValue(xp + '/fields/Su') == 'true',
                }
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"PremixedXiParams lookup failed: {e}")
            return {
                'enabled': False,
                'xiProfile': 'standard',
                'fuel': '',
                'oxidizer': '',
                'equivalenceRatio': 1.0,
                'xiModel': 'equilibrium',
                'suModel': 'unstrained',
                'xiEqModel': 'constant',
                'flameSpeedCorrelation': 'constant',
                'sigmaExt': 100.0,
                'raviPetersenCoeffs': '',
                'xiCoeff': 0.62,
                'xiShapeCoeff': 1.0,
                'uPrimeCoeff': 1.0,
                'constantSu': 0.4,
                'gulders': dict(cls._GULDERS_DEFAULTS),
                'fields': {
                    'b': True,
                    'ft': False,
                    'fu': False,
                    'egr': False,
                    'Xi': True,
                    'Su': True
                }
            }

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
        if 'xiProfile' in params:
            db.setValue(xp + '/xiProfile', params['xiProfile'])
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
        if 'fields' in params:
            for k, v in params['fields'].items():
                db.setValue(xp + f'/fields/{k}', 'true' if v else 'false')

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
                diffs[name] = float(sp.get('Dm', '1e-5'))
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
            db.addElementFromString('/models/speciesDiffusionCoefficients', f'<species name="{name}" Dm="{dm}" DT="0.0" xmlns="https://foamflow.org"/>')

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
            db.addElementFromString(
                xpath,
                f'<file role="{role}" src="{src}" target="{target}" xmlns="https://foamflow.org"/>'
            )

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
            for j in range(i + 1, len(species)):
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
            xml = (
                f'<reaction id="{_esc(rid)}" enabled="{enabled}" xmlns="https://foamflow.org">'
                f'<type>{_esc(r.get("type", "irreversibleArrhenius"))}</type>'
                f'<equation>{_esc(r.get("equation", ""))}</equation>'
                f'<A>{float(r.get("A", 0.0))}</A>'
                f'<beta>{float(r.get("beta", 0.0))}</beta>'
                f'<Ta>{float(r.get("Ta", 0.0))}</Ta>'
                '</reaction>'
            )
            db.addElementFromString(xp, xml)
