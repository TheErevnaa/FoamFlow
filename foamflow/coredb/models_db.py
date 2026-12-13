import logging
from enum import Enum

from foamflow.coredb import coredb

logger = logging.getLogger(__name__)


# --------------------------------------------------------------- FF-0115 ---
# One leaf defaults one leaf.  These three replace a per-function `try` whose
# handler returned a hardcoded default DICTIONARY: a single unparseable value
# discarded every sibling the user had set, and said so at `logger.debug`.


def _readerDB(db):
    """The receiver for a model read when the caller did not name one.

    FF-0115 item 1.  Was `coredb.CoreDB()`, the EDITABLE singleton, which
    returns the literal `$NAME` for a leaf carrying a batch parameter.  The
    reader resolves it.  Every one of the thirty call sites passes no `db`, so
    this fallback -- not the call site -- decided the receiver at all of them.

    The import is here and not at module scope because it cannot be at module
    scope: `coredb_reader` imports `material_db`, which imports this module.
    The receiver could not be corrected where it is declared, which is worth
    knowing before someone tries to tidy it upward.
    """
    if db is not None:
        return db
    from foamflow.coredb.coredb_reader import CoreDBReader
    return CoreDBReader()


def _asBool(raw):
    """`'true'` and nothing else, named so a failed cast can say what it was."""
    return raw == 'true'


def _raw(db, xpath):
    """The stored string, or None if this project has no such leaf.

    An absent leaf is an OLDER PROJECT, which is what the surrounding `try`
    was written for and is not a defect.  It stays at debug.
    """
    from foamflow.coredb.libdb import ValueException
    try:
        return db.getValue(xpath)
    except LookupError:
        logger.debug('%s is absent from this project; using the default', xpath)
        return None
    except ValueException as ex:
        # The read-only receiver this entry installed RESOLVES `$name`, and
        # raises when the name is not in its cached mapping. Reported loudly
        # and charged to the ONE leaf, exactly as an unreadable value is: a
        # reader holding a default for every leaf must not take its caller
        # down over one of them. The message already names the parameter and
        # the xpath, so it is passed through rather than re-worded.
        logger.error(
            '%s could not be resolved (%s). This ONE value falls back to its '
            'default; every sibling the user set is kept.', xpath, ex)
        return None


def _cast(raw, default, cast, xpath):
    """Convert one stored string, defaulting THAT key and no other.

    A conversion failure is not an old project.  It is a value the product
    cannot read, and under FF-0115 it must not take the user's other settings
    with it, so it is reported at ERROR and costs exactly one key.
    """
    if raw is None or raw == '':
        return default
    if cast is None:
        return raw
    try:
        return cast(raw)
    except (ValueError, TypeError):
        logger.error(
            '%s holds %r, which %s cannot read. This ONE value falls back to '
            '%r; every sibling the user set is kept. Before FF-0115 the whole '
            'block reverted to hardcoded defaults and said so at debug level.',
            xpath, raw, getattr(cast, '__name__', cast), default)
        return default


def _leaf(db, xpath, default, cast=None):
    """`_raw` then `_cast`: the ordinary case, one call."""
    return _cast(_raw(db, xpath), default, cast, xpath)


class IndexedEnum(Enum):
    def __new__(cls, *args, **kwargs):
        obj = object.__new__(cls)
        obj.index = len(cls.__members__)
        return obj

    @classmethod
    def byIndex(cls, index):
        for member in cls.__members__.values():
            if member.index == index:
                return member

        raise KeyError(index)


class MultiphaseModel(Enum):
    OFF = 'off'
    VOLUME_OF_FLUID = 'volumeOfFluid'
    EULER_EULER = 'eulerEuler'
    COMPRESSIBLE_VOF = 'compressibleVoF'
    DRIFT_FLUX = 'driftFlux'


class RadiationModel(Enum):
    OFF = 'off'
    P1 = 'p1'
    FVDOM = 'fvdom'
    VIEW_FACTOR = 'viewfactor'
    OPAQUE_SOLID = 'opaqueSolid'


class FilmModel(Enum):
    OFF = 'off'
    ISOTHERMAL = 'isothermal'
    THERMAL = 'thermal'


class ModelsDB:
    MODELS_XPATH = '/models'
    # MRMP lane Z: MULTIPHASE_MODELS_XPATH deleted; the model is per region (RegionDB.multiphaseXPath(rname))
    SPECIES_MODELS_XPATH    = '/models/speciesModels'
    ENERGY_MODELS_XPATH     = '/models/energyModels'
    RADIATION_MODELS_XPATH  = '/models/radiationModels'
    DYNAMIC_MESH_XPATH      = '/models/dynamicMesh'

    # MRMP / FF-0841 (lane Z): the transitional delegates getMultiphaseModel, setMultiphaseModel,
    # isMultiphaseModelOn, isEulerEulerModel, isCompressibleVoF and isDriftFlux are deleted. Per region:
    # RegionDB.getMultiphaseModel / setMultiphase / isMultiphaseRegion / isEulerEulerRegion /
    # isCompressibleVoFRegion / isDriftFluxRegion (rname). Case level: anyMultiphaseRegion,
    # multiphaseModelsInCase, anyEulerEulerRegion, anyVoFSolverRegion (end of this module) and
    # RegionDB.caseMultiphaseModel (the case command only). The lines below keep the register-cited
    # line numbers of this module.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    # ── Radiation ──────────────────────────────────────────────

    @classmethod
    def getRadiationModel(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        try:
            val = db.getValue(cls.RADIATION_MODELS_XPATH + '/model')
            return RadiationModel(val)
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"RadiationModel lookup failed: {e}")
            return RadiationModel.OFF

    @classmethod
    def setRadiationModel(cls, model, db=None):
        """Set the radiation model. Accepts RadiationModel enum or string."""
        if db is None:
            import warnings
            warnings.warn("setRadiationModel without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        if isinstance(model, RadiationModel):
            val = model.value
        else:
            val = str(model)
        db.setValue(cls.RADIATION_MODELS_XPATH + '/model', val)

    @classmethod
    def isRadiationModelOn(cls, db=None):
        return cls.getRadiationModel(db) != RadiationModel.OFF

    @classmethod
    def isBuoyancyForceOn(cls, db=None):
        """True when the plain-p buoyancyForce formulation is selected (as
        opposed to the p_rgh hydrostatic split). Optional element — defaults
        to False when absent (backward compatible)."""
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.MODELS_XPATH + '/buoyancyForce') == 'true'
        except (LookupError, ValueError, TypeError):
            return False

    @classmethod
    def setFvDOMParams(cls, nPhi=2, nTheta=2, maxIter=10, tolerance=1e-3, db=None):
        """Set the fvDOMCoeffs values v13 actually reads.

        There is no writeExplicitIntensityFields parameter: the keyword exists
        only in OpenFOAM.com, and Foundation v13 has no read for it anywhere
        (finding RAD-C-03).
        """
        if db is None:
            import warnings
            warnings.warn("setFvDOMParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xpath = cls.RADIATION_MODELS_XPATH + '/fvDOM'
        if not db.exists(cls.RADIATION_MODELS_XPATH):
            db.addElementFromString('/models', '<radiationModels xmlns="https://foamflow.org"/>')
        if not db.exists(xpath):
            db.addElementFromString(cls.RADIATION_MODELS_XPATH, '<fvDOM xmlns="https://foamflow.org"/>')

        for k, v in [('nPhi', nPhi), ('nTheta', nTheta), ('maxIter', maxIter), ('tolerance', tolerance)]:
            path = xpath + '/' + k
            if not db.exists(path):
                db.addElementFromString(xpath, f'<{k} xmlns="https://foamflow.org"/>')
            db.setValue(path, str(v))

    @classmethod
    def getFvDOMParams(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xpath = cls.RADIATION_MODELS_XPATH + '/fvDOM'
        try:
            return {
                'nPhi': int(db.getValue(xpath + '/nPhi') or 2),
                'nTheta': int(db.getValue(xpath + '/nTheta') or 2),
                'maxIter': int(db.getValue(xpath + '/maxIter') or 50),
                'tolerance': _leaf(db, xpath + '/tolerance', 0.0, float),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.error(f"FvDOMParams lookup failed: {e}")
            return {'nPhi': 2, 'nTheta': 2, 'maxIter': 50, 'tolerance': 0.0}  # DF-02/03: fvDOM.C:297-305

    @classmethod
    def _viewFactorFlag(cls, leaf: str, default: str, db=None) -> str:
        """Read a viewFactorCoeffs switch as the OpenFOAM word v13 expects.

        viewFactor::initialise() reads both with readBool(coeffs_.lookup(...))
        and no default, so the emitted block must always carry them
        (viewFactor.C:198 and :223).
        """
        if db is None:
            db = coredb.CoreDB()
        try:
            raw = db.getValue(cls.RADIATION_MODELS_XPATH + '/viewFactor/' + leaf)
        except (LookupError, ValueError, TypeError):
            raw = None
        value = (raw or default).strip().lower()
        return 'true' if value in ('true', '1', 'yes', 'on') else 'false'

    @classmethod
    def getViewFactorSmoothing(cls, db=None) -> str:
        return cls._viewFactorFlag('smoothing', 'false', db)

    @classmethod
    def getViewFactorConstantEmissivity(cls, db=None) -> str:
        return cls._viewFactorFlag('constantEmissivity', 'true', db)

    @classmethod
    def setAbsorptionParams(cls, model='constant', absorptivity=0.5, emissivity=0.5, E=0.0, db=None):
        if db is None:
            import warnings
            warnings.warn("setAbsorptionParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xpath = cls.RADIATION_MODELS_XPATH + '/absorptionEmission'
        if not db.exists(cls.RADIATION_MODELS_XPATH):
            db.addElementFromString('/models', '<radiationModels xmlns="https://foamflow.org"/>')
        if not db.exists(xpath):
            db.addElementFromString(cls.RADIATION_MODELS_XPATH, '<absorptionEmission xmlns="https://foamflow.org"/>')
        
        if not db.exists(xpath + '/model'):
            db.addElementFromString(xpath, '<model xmlns="https://foamflow.org"/>')
        db.setValue(xpath + '/model', model)

        if not db.exists(xpath + '/constant'):
            db.addElementFromString(xpath, '<constant xmlns="https://foamflow.org"/>')
        
        for k, v in [('absorptivity', absorptivity), ('emissivity', emissivity), ('E', E)]:
            path = xpath + '/constant/' + k
            if not db.exists(path):
                db.addElementFromString(xpath + '/constant', f'<{k} xmlns="https://foamflow.org"/>')
            db.setValue(path, str(v))

    @classmethod
    def getAbsorptionParams(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xpath = cls.RADIATION_MODELS_XPATH + '/absorptionEmission'
        try:
            return {
                'model': db.getValue(xpath + '/model') or 'none',
                'absorptivity': _leaf(db, xpath + '/constant/absorptivity', 0.5, float),
                'emissivity': _leaf(db, xpath + '/constant/emissivity', 0.5, float),
                'E': _leaf(db, xpath + '/constant/E', 0.0, float),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.error(f"AbsorptionParams lookup failed: {e}")
            return {'model': _leaf(db, xpath + '/model', 'none'), 'absorptivity': 0.5, 'emissivity': 0.5, 'E': 0.0}

    @classmethod
    def getSootModel(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.RADIATION_MODELS_XPATH + '/soot/model') or 'none'
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"SootModel lookup failed: {e}")
            return 'none'

    @classmethod
    def setSootModel(cls, model, db=None):
        if db is None:
            import warnings
            warnings.warn("setSootModel without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.RADIATION_MODELS_XPATH + '/soot/model', model)

    @classmethod
    def getScatterModel(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        try:
            return {
                'model': db.getValue(cls.RADIATION_MODELS_XPATH + '/scatter/model') or 'none',
                'sigma': _leaf(db, cls.RADIATION_MODELS_XPATH + '/scatter/constant/sigma', 0.0, float),
                # C is minOccurs=0: an older project has none, so isotropic.
                'C': cls._scatterC(db),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.error(f"ScatterModel lookup failed: {e}")
            m = _leaf(db, cls.RADIATION_MODELS_XPATH + '/scatter/model', '')
            return {'model': m or 'none', 'sigma': 0.0, 'C': 0.0}

    @classmethod
    def _scatterC(cls, db):
        try:
            return float(db.getValue(cls.RADIATION_MODELS_XPATH + '/scatter/constant/C') or 0.0)
        except (LookupError, ValueError, TypeError):
            return 0.0

    @classmethod
    def setScatterModel(cls, model, sigma=0.0, C=0.0, db=None):
        if db is None:
            import warnings
            warnings.warn("setScatterModel without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.RADIATION_MODELS_XPATH + '/scatter/model', model)
        db.setValue(cls.RADIATION_MODELS_XPATH + '/scatter/constant/sigma', str(sigma))
        db.setValue(cls.RADIATION_MODELS_XPATH + '/scatter/constant/C', str(C))

    @classmethod
    def getSolarLoadEnabled(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        try:
            return db.getValue(cls.RADIATION_MODELS_XPATH + '/solarLoad/enabled') == 'true' and (not _solarSavedBeforeHeatRoute(db, cls.RADIATION_MODELS_XPATH) or _carriesSolarLoad(cls.getRadiationModel(db)))  # SOLAR-D1: pre-wave rule
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"SolarLoadEnabled lookup failed: {e}")
            return False

    @classmethod
    def setSolarLoadEnabled(cls, enabled, db=None):
        if db is None:
            import warnings
            warnings.warn("setSolarLoadEnabled without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(cls.RADIATION_MODELS_XPATH + '/solarLoad/enabled', 'true' if enabled else 'false')

    @classmethod
    def getSolarLoadParams(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xp = cls.RADIATION_MODELS_XPATH + '/solarLoad'
        
        def get_val(subpath, default=''):
            path = xp + '/' + subpath
            if db.exists(path):
                try:
                    return db.getValue(path)
                except (LookupError, ValueError, TypeError) as e:
                    logger.debug(f"get_val lookup failed for {path}: {e}")
            return default

        try:
            return {
                'targetMode': _supportedSolarTargetMode(get_val('targetMode', 'auto')),
                'sunMode': get_val('sunMode', 'constantVector'),
                'shadowingMethod': _supportedSolarShadowing(get_val('shadowingMethod', 'fastProjected')),
                'latitude': float(get_val('latitude', '0.0') or 0.0),
                'longitude': float(get_val('longitude', '0.0') or 0.0),
                'timezone': float(get_val('timezone', '0.0') or 0.0),
                'date': get_val('date', '2026-06-01'),
                'time': get_val('time', '12:00:00'),
                'sunVector': get_val('sunVector', '(0 0 -1)'),
                'DNI': float(get_val('DNI', '800.0') or 800.0),
                'DHI': float(get_val('DHI', '100.0') or 100.0),
                'GHI': float(get_val('GHI', '0.0') or 0.0),
                'albedo': float(get_val('albedo', '0.2') or 0.2),
                'targetPatches': get_val('targetPatches', ''),
                'occluderPatches': get_val('occluderPatches', ''),
                'selfShadowing': get_val('selfShadowing', 'false') == 'true',
                'heatRoute': _supportedSolarHeatRoute(get_val('heatRoute', None) or _solarPreWaveHeatRoute(db, cls)),  # SOLAR-D1
                'northVector': get_val('northVector', '(0 1 0)') or '(0 1 0)',
                'upVector': get_val('upVector', '(0 0 1)') or '(0 0 1)',
                'fluidSidePatches': get_val('fluidSidePatches', ''),
                'followSun': get_val('followSun', 'false') == 'true',
                'sunUpdateInterval': float(get_val('sunUpdateInterval', '900') or 900.0),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"SolarLoadParams lookup failed: {e}")
            return {
                'targetMode': 'auto',
                'sunMode': 'constantVector',
                'shadowingMethod': 'fastProjected',
                'latitude': 0.0,
                'longitude': 0.0,
                'timezone': 0.0,
                'date': '2026-06-01',
                'time': '12:00:00',
                'sunVector': '(0 0 -1)',
                'DNI': 800.0,
                'DHI': 100.0,
                'GHI': 0.0,
                'albedo': 0.2,
                'targetPatches': '',
                'occluderPatches': '',
                'selfShadowing': False,
                'heatRoute': 'wallHeatSource',
                'northVector': '(0 1 0)',
                'upVector': '(0 0 1)',
                'fluidSidePatches': '',
                'followSun': False,
                'sunUpdateInterval': 900.0,
            }

    @classmethod
    def setSolarLoadParams(cls, params, db=None):
        if db is None:
            import warnings
            warnings.warn("setSolarLoadParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.RADIATION_MODELS_XPATH + '/solarLoad'
        if not db.exists(cls.RADIATION_MODELS_XPATH):
            db.addElementFromString('/models', '<radiationModels xmlns="https://foamflow.org"/>')
        if not db.exists(xp):
            db.addElementFromString(cls.RADIATION_MODELS_XPATH, '<solarLoad xmlns="https://foamflow.org"/>')
        
        # Sequence of allowed elements in solarLoad from foamflow.cfg.xsd
        allowed_keys = [
            'enabled', 'targetMode', 'sunMode', 'shadowingMethod',
            'latitude', 'longitude', 'timezone', 'date', 'time',
            'sunVector', 'DNI', 'DHI', 'GHI', 'albedo', 'targetPatches',
            'occluderPatches', 'selfShadowing',
            # FA-A75 (2026-11-14): optional leaves, appended in schema order
            'heatRoute', 'northVector', 'upVector', 'fluidSidePatches',
            'followSun', 'sunUpdateInterval',
        ]
        
        for k in allowed_keys:
            path = xp + '/' + k
            if not db.exists(path):
                if k not in params and k in _SOLAR_OPTIONAL_LEAVES:
                    continue
                db.addElementFromString(xp, f'<{k} xmlns="https://foamflow.org"/>')
                if k == 'enabled':
                    db.setValue(path, 'false')
            
            if k in params:
                val = params[k]
                if isinstance(val, bool):
                    val = 'true' if val else 'false'
                db.setValue(path, str(val))

    @classmethod
    def getViewFactorParams(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xp = cls.RADIATION_MODELS_XPATH + '/viewFactor'
        
        def get_val(subpath, default=''):
            path = xp + '/' + subpath
            if db.exists(path):
                try:
                    return db.getValue(path)
                except (LookupError, ValueError, TypeError) as e:
                    logger.debug(f"get_val lookup failed for {path}: {e}")
            return default

        try:
            return {
                'enabledPatches': get_val('enabledPatches', ''),
                'smoothing': get_val('smoothing', 'false') == 'true',
                'constantEmissivity': get_val('constantEmissivity', 'true') == 'true',
                'dictMode': get_val('agglomeration/dictMode', 'auto'),
                'runFaceAgglomerate': get_val('preprocess/runFaceAgglomerate', 'false') == 'true',
                'runViewFactorsGen': get_val('preprocess/runViewFactorsGen', 'false') == 'true',
                'reuseExisting': get_val('preprocess/reuseExisting', 'false') == 'true',
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"ViewFactorParams lookup failed: {e}")
            return {
                'enabledPatches': '',
                'smoothing': False,
                'constantEmissivity': True,
                'dictMode': 'auto',
                'runFaceAgglomerate': False,
                'runViewFactorsGen': False,
                'reuseExisting': False,
            }

    @classmethod
    def setViewFactorParams(cls, params, db=None):
        if db is None:
            import warnings
            warnings.warn("setViewFactorParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = cls.RADIATION_MODELS_XPATH + '/viewFactor'
        if not db.exists(cls.RADIATION_MODELS_XPATH):
            db.addElementFromString('/models', '<radiationModels xmlns="https://foamflow.org"/>')
        if not db.exists(xp):
            db.addElementFromString(cls.RADIATION_MODELS_XPATH, '<viewFactor xmlns="https://foamflow.org"/>')

        # Strictly build the allowed nodes in XSD sequence order:
        # 1. enabledPatches
        if not db.exists(xp + '/enabledPatches'):
            db.addElementFromString(xp, '<enabledPatches xmlns="https://foamflow.org"/>')
        if 'enabledPatches' in params:
            db.setValue(xp + '/enabledPatches', params['enabledPatches'])

        # 2. smoothing / constantEmissivity -- these sit between enabledPatches
        # and agglomeration in the XSD sequence, and the sequence is strict, so
        # they must be created here rather than appended at the end.
        # viewFactor::initialise() reads both with readBool(coeffs_.lookup(...))
        # and no default (viewFactor.C:198, :223), so the generated block always
        # carries them.
        for leaf, default in (('smoothing', False), ('constantEmissivity', True)):
            if not db.exists(xp + '/' + leaf):
                db.addElementFromString(
                    xp, f'<{leaf} xmlns="https://foamflow.org"/>')
            if leaf in params:
                db.setValue(xp + '/' + leaf, 'true' if params[leaf] else 'false')
            elif not (db.getValue(xp + '/' + leaf) or '').strip():
                db.setValue(xp + '/' + leaf, 'true' if default else 'false')

        # 3. agglomeration
        if not db.exists(xp + '/agglomeration'):
            db.addElementFromString(xp, '<agglomeration xmlns="https://foamflow.org"/>')
        if not db.exists(xp + '/agglomeration/dictMode'):
            db.addElementFromString(xp + '/agglomeration', '<dictMode xmlns="https://foamflow.org"/>')
        if 'dictMode' in params:
            db.setValue(xp + '/agglomeration/dictMode', params['dictMode'])

        # 4. preprocess
        if not db.exists(xp + '/preprocess'):
            db.addElementFromString(xp, '<preprocess xmlns="https://foamflow.org"/>')
            
        if not db.exists(xp + '/preprocess/runFaceAgglomerate'):
            db.addElementFromString(xp + '/preprocess', '<runFaceAgglomerate xmlns="https://foamflow.org"/>')
        if 'runFaceAgglomerate' in params:
            db.setValue(xp + '/preprocess/runFaceAgglomerate', 'true' if params['runFaceAgglomerate'] else 'false')
            
        if not db.exists(xp + '/preprocess/runViewFactorsGen'):
            db.addElementFromString(xp + '/preprocess', '<runViewFactorsGen xmlns="https://foamflow.org"/>')
        if 'runViewFactorsGen' in params:
            db.setValue(xp + '/preprocess/runViewFactorsGen', 'true' if params['runViewFactorsGen'] else 'false')
            
        if not db.exists(xp + '/preprocess/reuseExisting'):
            db.addElementFromString(xp + '/preprocess', '<reuseExisting xmlns="https://foamflow.org"/>')
        if 'reuseExisting' in params:
            db.setValue(xp + '/preprocess/reuseExisting', 'true' if params['reuseExisting'] else 'false')

    # ── constant/fvModels ───────────────────────────────────────────────────

    @classmethod
    def getConstantFvModels(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xp = cls.MODELS_XPATH + '/fvModels'

        def text(relpath, default=''):
            try:
                return db.getValue(xp + '/' + relpath) or default
            except (LookupError, ValueError, TypeError) as e:
                logger.debug(f"constant fvModels '{relpath}' lookup failed: {e}")
                return default

        def enabled(relpath):
            try:
                return db.getAttribute(xp + '/' + relpath, 'disabled') == 'false'
            except (LookupError, ValueError, TypeError) as e:
                logger.debug(f"constant fvModels '{relpath}' enabled lookup failed: {e}")
                return False

        def vec(relpath):
            try:
                return db.getVector(xp + '/' + relpath)
            except (LookupError, ValueError, TypeError) as e:
                logger.debug(f"constant fvModels '{relpath}' vector lookup failed: {e}")
                return [0.0, 0.0, 0.0]

        return {
            'cavitation': {
                'coeffStyle': text('cavitation/coeffStyle', 'auto'),
            },
            'vofTurbulenceDamping': {
                'enabled': enabled('vofTurbulenceDamping'),
                'delta': text('vofTurbulenceDamping/delta', '1e-4'),
            },
            'phaseLimitStabilisation': {
                'enabled': enabled('phaseLimitStabilisation'),
                'field': text('phaseLimitStabilisation/field', 'sigma.liquid'),
                'rate': text('phaseLimitStabilisation/rate', 'rLambda.liquid'),
                'residualAlpha': text('phaseLimitStabilisation/residualAlpha', '5e-3'),
            },
            'zeroDimensionalFixedPressure': {
                'enabled': enabled('zeroDimensionalFixedPressure'),
                'pressure': text('zeroDimensionalFixedPressure/pressure', '101325'),
            },
            # GAP-V04-14: zeroDimensionalMassSource.C:45-57
            'zeroDimensionalMassSource': {
                'enabled': enabled('zeroDimensionalMassSource'),
                'massFlowRate': text('zeroDimensionalMassSource/massFlowRate', '1e-4'),
            },
            # GAP-V04-2 buoyancyEnergy.C:51-60, GAP-V04-13 viscousHeating.C:50-53
            'buoyancyEnergy': {
                'enabled': enabled('buoyancyEnergy'),
                'phase': text('buoyancyEnergy/phase', ''),
                'UName': text('buoyancyEnergy/UName', ''),
            },
            # GAP-V04-7: heatTransfer.C:53-68
            'heatTransfer': {
                'enabled': enabled('heatTransfer'),
                'semiImplicit': text('heatTransfer/semiImplicit', 'false'),
                'cellZone': text('heatTransfer/cellZone', 'all'),
                'Ta': text('heatTransfer/Ta', ''),
                'Av': text('heatTransfer/Av', ''),
                'AoV': text('heatTransfer/AoV', ''),
                'heatTransferCoefficientModel': text('heatTransfer/heatTransferCoefficientModel', 'constant'),
                'htc': text('heatTransfer/htc', ''),
                'htcFunc': text('heatTransfer/htcFunc', ''),
                'htcU': text('heatTransfer/htcU', ''),
                'htcA': text('heatTransfer/htcA', ''),
                'htcB': text('heatTransfer/htcB', ''),
                'htcC': text('heatTransfer/htcC', ''),
                'htcL': text('heatTransfer/htcL', ''),
                'htcPr': text('heatTransfer/htcPr', ''),
                'phase': text('heatTransfer/phase', ''),
                'TName': text('heatTransfer/TName', ''),
            },
            'viscousHeating': {
                'enabled': enabled('viscousHeating'),
                'phase': text('viscousHeating/phase', ''),
            },
            'ouForce': {
                'enabled': enabled('ouForce'),
                'sigma': text('ouForce/sigma', '0.090295'),
                'alpha': text('ouForce/alpha', '0.81532'),
                'kUpper': text('ouForce/kUpper', '10'),
                'kLower': text('ouForce/kLower', '7'),
            },
            'xiIgnition': {
                'enabled': enabled('xiIgnition'),
                'type': text('xiIgnition/type', 'bXiIgnited'),
                'cellZone': text('xiIgnition/cellZone', 'ignition'),
                'start': text('xiIgnition/start', '-15'),
                'duration': text('xiIgnition/duration', '20'),
                'strength': text('xiIgnition/strength', '2'),
                'xiCorrType': text('xiIgnition/xiCorr/type', 'spherical'),
                'xiCorrCellZone': text('xiIgnition/xiCorr/cellZone', 'all'),
                'xiCorrThickness': text('xiIgnition/xiCorr/thickness', '0.001'),
                'xiCorrCylinderFraction': text('xiIgnition/xiCorr/cylinderFraction', '0.25'),
                'xiCorrBMin': text('xiIgnition/xiCorr/bMin', ''),
                'xiCorrSphereFraction': text('xiIgnition/xiCorr/sphereFraction', ''),
                'period': text('xiIgnition/period', '720'),
                'combustionDuration': text('xiIgnition/combustionDuration', '245'),
            },
            'isotropicDamping': {
                'enabled': enabled('isotropicDamping'),
                'origin': vec('isotropicDamping/origin'),
                'direction': vec('isotropicDamping/direction'),
                'scaleStart': text('isotropicDamping/scaleStart', '0'),
                'scaleDuration': text('isotropicDamping/scaleDuration', '600'),
                'lambdaValue': text('isotropicDamping/lambda', '0.5'),
                'value': vec('isotropicDamping/value'),
                'scaleType': text('isotropicDamping/scaleType', 'halfCosineRamp'),
                'UName': text('isotropicDamping/UName', ''),
            },
            # GAP-V04-12: verticalDamping.C:45-79 / forcing.C:45-103
            'verticalDamping': {
                'enabled': enabled('verticalDamping'),
                'origin': vec('verticalDamping/origin'),
                'direction': vec('verticalDamping/direction'),
                'scaleStart': text('verticalDamping/scaleStart', '0'),
                'scaleDuration': text('verticalDamping/scaleDuration', '600'),
                'lambdaValue': text('verticalDamping/lambda', '1'),
                'lambdaBoundary': text('verticalDamping/lambdaBoundary', ''),
                'writeForceFields': text('verticalDamping/writeForceFields', 'false'),
                'scaleType': text('verticalDamping/scaleType', 'halfCosineRamp'),
                'UName': text('verticalDamping/UName', ''),
            },
            'waveForcing': {
                'enabled': enabled('waveForcing'),
                'liquidPhase': text('waveForcing/liquidPhase', 'water'),
                'origins': text('waveForcing/origins', ''),
                'directions': text('waveForcing/directions', ''),
                'scaleStart': text('waveForcing/scaleStart', '0'),
                'scaleDuration': text('waveForcing/scaleDuration', '0.5'),
                'lambdaCoeff': text('waveForcing/lambdaCoeff', '5'),
                'lambdaBoundaryCoeff': text('waveForcing/lambdaBoundaryCoeff', '0'),
                'lambdaValue': text('waveForcing/lambdaValue', '0.5'),
                'writeForceFields': text('waveForcing/writeForceFields', 'false'),
                'lambdaSpecification': text('waveForcing/lambdaSpecification', 'lambdaCoeff'),
                'scaleType': text('waveForcing/scaleType', 'halfCosineRamp'),
                'UName': text('waveForcing/UName', ''),
            },
            'interRegionHeatTransfer': {
                'enabled': enabled('interRegionHeatTransfer'),
                'nbrRegion': text('interRegionHeatTransfer/nbrRegion', ''),
                'master': text('interRegionHeatTransfer/master', 'false'),
                'interpolationMethod': text('interRegionHeatTransfer/interpolationMethod', 'intersection'),
                'semiImplicit': text('interRegionHeatTransfer/semiImplicit', 'false'),
                # SMC-001/002 (blank = not written)
                'Av': text('interRegionHeatTransfer/Av', ''),
                'AoV': text('interRegionHeatTransfer/AoV', ''),
                'heatTransferCoefficientModel': text(
                    'interRegionHeatTransfer/heatTransferCoefficientModel', ''),
                'htc': text('interRegionHeatTransfer/htc', ''),
                'htcFunc': text('interRegionHeatTransfer/htcFunc', ''),
                'htcU': text('interRegionHeatTransfer/htcU', ''),
                'htcUNbr': text('interRegionHeatTransfer/htcUNbr', ''),
                'htcA': text('interRegionHeatTransfer/htcA', ''),
                'htcB': text('interRegionHeatTransfer/htcB', ''),
                'htcC': text('interRegionHeatTransfer/htcC', ''),
                'htcL': text('interRegionHeatTransfer/htcL', ''),
                'htcPr': text('interRegionHeatTransfer/htcPr', ''),
                'fieldNames': text('interRegionHeatTransfer/fieldNames', ''),
            },
            'interRegionPorosityForce': {
                'enabled': enabled('interRegionPorosityForce'),
                'nbrRegion': text('interRegionPorosityForce/nbrRegion', ''),
                'interpolationMethod': text('interRegionPorosityForce/interpolationMethod', 'intersection'),
                'd': vec('interRegionPorosityForce/d'),
                'f': vec('interRegionPorosityForce/f'),
                'origin': vec('interRegionPorosityForce/origin'),
                'e1': vec('interRegionPorosityForce/e1'),
                'e2': vec('interRegionPorosityForce/e2'),
                'fieldNames': text('interRegionPorosityForce/fieldNames', ''),
                'coordinateSystemName': text('interRegionPorosityForce/coordinateSystemName', ''),
            },
            'rotorDisk': {
                'enabled': enabled('rotorDisk'),
                'cellZone': text('rotorDisk/cellZone', 'rotatingZone'),
                'nBlades': text('rotorDisk/nBlades', '3'),
                'tipEffect': text('rotorDisk/tipEffect', '0.96'),
                'inletFlowType': text('rotorDisk/inletFlowType', 'local'),
                'inletVelocity': vec('rotorDisk/inletVelocity'),
                'origin': vec('rotorDisk/origin'),
                'axis': vec('rotorDisk/axis'),
                'refDirection': vec('rotorDisk/refDirection'),
                'omega': text('rotorDisk/omega', '1000 [rpm]'),
                'trimModel': text('rotorDisk/trimModel', 'fixedTrim'),
                # fixedTrim pitch angles (degrees) — v13 fixedTrim::read looks
                # all three up unconditionally from the <trimModel>Coeffs dict.
                'theta0': text('rotorDisk/theta0', '0'),
                'theta1c': text('rotorDisk/theta1c', '0'),
                'theta1s': text('rotorDisk/theta1s', '0'),
                'beta0': text('rotorDisk/beta0', '0'),
                'beta1c': text('rotorDisk/beta1c', '0'),
                'beta2s': text('rotorDisk/beta2s', '0'),
                'rhoRef': text('rotorDisk/rhoRef', ''),
                'blade': text('rotorDisk/blade', ''),
                'profiles': text('rotorDisk/profiles', ''),
                # SMC-026
                'geometryMode': text('rotorDisk/geometryMode', 'specified'),
                'pointAbove': text('rotorDisk/pointAbove', ''),
                'targetTrim': text('rotorDisk/targetTrim', ''),
                'inletNormalVelocity': text('rotorDisk/inletNormalVelocity', ''),
                'UName': text('rotorDisk/UName', ''),
                # GAP-V04-69..82: targetCoeffTrim.C:223-250 keywords ('' = not set)
                'targetCoeffTrim': {
                    key: text('rotorDisk/targetCoeffTrim/' + key, '')
                    for key in ('useCoeffs', 'thrust', 'pitch', 'roll', 'theta0Ini',
                                'theta1cIni', 'theta1sIni', 'calcFrequency', 'alpha',
                                'nIter', 'tol', 'relax', 'dTheta')},
            },
            'phaseTurbulenceStabilisation': {
                'enabled': enabled('phaseTurbulenceStabilisation'),
                'alphaInversion': text('phaseTurbulenceStabilisation/alphaInversion', '0.1'),
                # GG-585: '' (nothing stored) = every moving phase, as before.
                'phases': text('phaseTurbulenceStabilisation/phases', ''),
            },
            'phaseChange': {
                'enabled': enabled('phaseChange'),
                # mechanism selects the fvModel: heatTransferLimitedPhaseChange
                # (steamInjection/wallBoiling) or massDiffusionLimitedPhaseChange
                # (multicomponent bubbleColumnEvaporating[Dissolving|Reacting]).
                'mechanism': text('phaseChange/mechanism', 'heatTransferLimitedPhaseChange'),
                'phases': text('phaseChange/phases', ''),
                'energySemiImplicit': text('phaseChange/energySemiImplicit', 'yes'),
                'pressureImplicit': text('phaseChange/pressureImplicit', 'no'),
                'saturationType': text('phaseChange/saturationTemperature/type', 'constant'),
                'saturationValue': text('phaseChange/saturationTemperature/value', '372.76'), 'saturationCoeffs': {'A': text('phaseChange/saturationTemperature/A', ''), 'B': text('phaseChange/saturationTemperature/B', ''), 'C': text('phaseChange/saturationTemperature/C', ''), 'coefficients': text('phaseChange/saturationTemperature/coefficients', '')},  # Antoine / polynomial (saturation_models)
                # massDiffusion-only: a YAML list of interface-composition entries
                # [{frame, type, species, Le, pSat|k}, ...] plus the diffusive block.
                'interfaceComposition': text('phaseChange/interfaceComposition', ''),
                # GAP-V05-45: function1 Tsat(p) table rows
                'saturationValues': text('phaseChange/saturationTemperature/values', ''),
                'diffusiveBlending': text('phaseChange/diffusiveBlending', 'heatAndDiffusiveMassTransfer'),
                'diffusiveCorrelation': text('phaseChange/diffusiveCorrelation', 'Frossling'),
                'diffusiveLe': text('phaseChange/diffusiveLe', '1.0'),
                'C': text('phaseChange/C', '0.1'),  # GAP-V04-4/5 coefficient mechanisms
            },
            # Structured wall-boiling fvModels stack (wallBoiling family + boilingBed):
            # a YAML list of typed fvModels (heatTransferLimitedPhaseChange with a
            # function1-table saturation, wallBoiling / phaseSurfaceBoiling with the
            # 4 nested physics sub-models, semiImplicitSource). Replaces the expertRaw
            # wall-boiling blob.
            'wallBoilingModels': text('wallBoilingModels', ''),
            # R2-fix5 GFVM: YAML list of registry-backed v13 fvModels.
            'additionalModels': text('additionalModels', ''),
            # GAP-V05-10/12..22: the structured wallBoiling / phaseSurfaceBoiling group.
            'wallBoiling': dict(
                {'enabled': enabled('wallBoiling')},
                **{k: text('wallBoiling/' + k, '') for k in WALL_BOILING_KEYS}),
            # GAP-V05-5/7/8/9/11: the structured multiphaseEuler fvModel groups.
            **{name: dict({'enabled': enabled(name)},
                          **{k: text(name + '/' + k, '') for k in keys})
               for name, keys in EULER_FV_MODEL_KEYS.items()},
        }

    # ── Species / Energy ──────────────────────────────────────

    @classmethod
    def isSpeciesModelOn(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        return db.getValue(ModelsDB.SPECIES_MODELS_XPATH) != 'off'

    @classmethod
    def isEnergyModelOn(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        return db.getValue(ModelsDB.ENERGY_MODELS_XPATH) == 'on'

    @classmethod
    def setEnergyModel(cls, enabled: bool, db=None):
        if db is None:
            import warnings
            warnings.warn("ModelsDB.setEnergyModel() called without explicit db", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(ModelsDB.ENERGY_MODELS_XPATH, 'on' if enabled else 'off')

    # ── Thin Film ─────────────────────────────────────────────

    @classmethod
    def getFilmModel(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        try:
            val = db.getValue('/models/filmModels/model')
            return FilmModel(val)
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmModel lookup failed: {e}")
            return FilmModel.OFF

    @classmethod
    def setFilmModel(cls, model, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmModel without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        if isinstance(model, FilmModel):
            val = model.value
        else:
            val = str(model)
        db.setValue('/models/filmModels/model', val)

    @classmethod
    def isFilmModelOn(cls, db=None):
        return cls.getFilmModel(db) != FilmModel.OFF

    @classmethod
    def filmRegionSolverModule(cls, db=None):
        """FA-A46-2: the solver module of the film region. OpenFOAM 13
        registers `film` (film.C:36, isothermalFilm + energy) and
        `isothermalFilm` (isothermalFilm.C:47) as two modules."""
        return 'isothermalFilm' if cls.getFilmModel(db) == FilmModel.ISOTHERMAL else 'film'

    @classmethod
    def isFilmRegion(cls, rname, params=None, db=None):
        """Does the region named `rname` take the film branch of a BC writer?

        FF-0101. This used to be an expression duplicated in three writers,
        and it asked the question backwards:

            (is_film_region_solver()
             and self._region.rname != params.get('primaryRegionName', ''))
            or (self._region.rname == params.get('filmRegionName', 'film')
                and ModelsDB.isFilmModelOn())

        "every region EXCEPT the one named as primary" is only the same thing
        as "the film region" while `primaryRegionName` names an actual primary
        region. Name the FILM region as primary and the exclusion lands on the
        film -- where clause two immediately rescues it -- while the solid
        region, excluded by nothing, takes the film branch and defaults its
        wall T to zeroGradient, which is exactly what the comment above the
        old expression was written to prevent. The same misfire happens with
        no bad choice at all: the product's default for the field is the
        literal string `fluid` (see getFilmParams below, and migrate.py's
        v57 insert), so on a film case whose primary region is called anything
        else, every region of it is treated as film.

        The question is now asked positively. A STANDALONE film case has one
        region and it is the film whatever the mesh called it -- that family is
        chosen precisely because the case is single-region
        (capability_registry.py, `isothermal_film_standalone`) -- so there is
        nothing to tell apart and nothing to compare. Only a case with more
        than one region compares names, and it compares against the name of
        the FILM, never against the name of something else.
        """
        from foamflow.openfoam.solver import findSolver
        cmd = findSolver()
        family = getattr(cmd, 'physics_family', None) if cmd else None

        if family == 'isothermal_film_standalone':
            return True

        if params is None:
            params = cls.getFilmParams(db)

        if family != 'isothermal_film_coupled' and not cls.isFilmModelOn(db):
            return False

        return rname == (params.get('filmRegionName') or 'film')

    @classmethod
    def getFilmParams(cls, db=None):
        # FF-0115.  `thickness` is one of the sixteen: a batch parameter on it
        # used to return this block's hardcoded defaults, `enabled: False`
        # among them -- the film model switched OFF, and every other film
        # setting the user made gone with it.
        db = _readerDB(db)
        xp = '/models/filmModels'
        return cls._filmCreatedPatchParams(db, xp) | {  # FILM-F5
            'enabled': _leaf(db, xp + '/enabled', False, _asBool),
            'solverModule': 'film' if cls.getFilmModel(db) == FilmModel.THERMAL else 'isothermalFilm',
            'couplingMode': _leaf(db, xp + '/couplingMode', 'standalone'),
            'filmRegionName': _leaf(db, xp + '/filmRegionName', 'film'),
            'primaryRegionName': _leaf(db, xp + '/primaryRegionName', 'fluid'),
            'sourcePatches': _leaf(db, xp + '/region/sourcePatches', ''),
            'filmWallPatches': _leaf(db, xp + '/region/filmWallPatches', ''),
            'filmSurfacePatches': _leaf(db, xp + '/region/filmSurfacePatches', ''),
            'meshMode': _leaf(db, xp + '/region/meshMode', 'existing'),
            'extrudeModel': _leaf(db, xp + '/region/extrudeModel', 'linearNormal'),
            'nLayers': _leaf(db, xp + '/region/nLayers', 1, int),
            'thickness': _leaf(db, xp + '/region/thickness', 1e-4, float),
        }

    @classmethod
    def setFilmParams(cls, params, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmParams without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels'
        if 'enabled' in params:
            db.setValue(xp + '/enabled', 'true' if params['enabled'] else 'false')
        if 'couplingMode' in params:
            db.setValue(xp + '/couplingMode', params['couplingMode'])
        if 'filmRegionName' in params:
            db.setValue(xp + '/filmRegionName', params['filmRegionName'])
        if 'primaryRegionName' in params:
            db.setValue(xp + '/primaryRegionName', params['primaryRegionName'])
        if 'sourcePatches' in params:
            db.setValue(xp + '/region/sourcePatches', params['sourcePatches'])
        if 'filmWallPatches' in params:
            db.setValue(xp + '/region/filmWallPatches', params['filmWallPatches'])
        if 'filmSurfacePatches' in params:
            db.setValue(xp + '/region/filmSurfacePatches', params['filmSurfacePatches'])
        if 'meshMode' in params:
            db.setValue(xp + '/region/meshMode', params['meshMode'])
        if 'extrudeModel' in params:
            db.setValue(xp + '/region/extrudeModel', params['extrudeModel'])
        if 'nLayers' in params:
            db.setValue(xp + '/region/nLayers', str(params['nLayers']))
        if 'thickness' in params:
            db.setValue(xp + '/region/thickness', str(params['thickness']))
        # FILM-F5: optional leaves, added on first use; an empty value on a project
        # or default value on a project without the leaf adds nothing (an old project stays)
        for key, default in (('extrudeDirection', 'outward'), ('filmWallPatchNames', ''),
                             ('topPatchTypes', ''), ('topPatchNames', '')):
            if key not in params:
                continue
            value = str(params[key] or '')
            if not db.exists(xp + '/region/' + key):
                if value in ('', default):
                    continue
                db.addElementFromString(xp + '/region', f'<{key} xmlns="https://foamflow.org"/>')
            db.setValue(xp + '/region/' + key, value)

    @staticmethod
    def _filmCreatedPatchParams(db, xp):
        """FILM-F5: the created patches (film_extrude.createdPatchEntries); optional leaves."""
        return {
            'extrudeDirection': _leaf(db, xp + '/region/extrudeDirection', 'outward'),
            'filmWallPatchNames': _leaf(db, xp + '/region/filmWallPatchNames', ''),
            'topPatchTypes': _leaf(db, xp + '/region/topPatchTypes', ''),
            'topPatchNames': _leaf(db, xp + '/region/topPatchNames', ''),
        }

    @classmethod
    def getFilmFields(cls, db=None):
        # FF-0115.  This is the block the entry measured: a batch parameter on
        # `delta` returned U=(0,0,0), p=0.0, alpha=1.0 over whatever the user
        # had typed.  Five siblings for one unreadable leaf.
        db = _readerDB(db)
        xp = '/models/filmModels/fields'
        return {
            'delta': _leaf(db, xp + '/delta', 1e-4, float),
            'U': {
                'x': _leaf(db, xp + '/U/x', 0.0, float),
                'y': _leaf(db, xp + '/U/y', 0.0, float),
                'z': _leaf(db, xp + '/U/z', 0.0, float),
            },
            'p': _leaf(db, xp + '/p', 0.0, float),
            'alpha': _leaf(db, xp + '/alpha', 1.0, float),
        }

    @classmethod
    def setFilmFields(cls, fields, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmFields without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/fields'
        if 'delta' in fields:
            db.setValue(xp + '/delta', str(fields['delta']))
        if 'U' in fields:
            db.setValue(xp + '/U/x', str(fields['U'].get('x', 0.0)))
            db.setValue(xp + '/U/y', str(fields['U'].get('y', 0.0)))
            db.setValue(xp + '/U/z', str(fields['U'].get('z', 0.0)))
        if 'p' in fields:
            db.setValue(xp + '/p', str(fields['p']))
        if 'alpha' in fields:
            db.setValue(xp + '/alpha', str(fields['alpha']))

    @classmethod
    def getFilmThermal(cls, db=None):
        # FF-0115, the second silencing row.  A batch parameter on
        # `temperature` used to return `enabled: False` and
        # `thermophysicalTransportModel: 'none'` while the database still held
        # `enabled` as true -- film thermal switched off by a value it could
        # not read.
        db = _readerDB(db)
        xp = '/models/filmModels/thermal'
        return {
            'enabled': _leaf(db, xp + '/enabled', False, _asBool),
            'temperature': _leaf(db, xp + '/temperature', 300.0, float),
            'thermophysicalTransportModel': _leaf(
                db, xp + '/thermophysicalTransportModel', 'none'),
        }

    @classmethod
    def setFilmThermal(cls, thermal, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmThermal without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/thermal'
        if 'enabled' in thermal:
            db.setValue(xp + '/enabled', 'true' if thermal['enabled'] else 'false')
        if 'temperature' in thermal:
            db.setValue(xp + '/temperature', str(thermal['temperature']))
        if 'thermophysicalTransportModel' in thermal:
            db.setValue(xp + '/thermophysicalTransportModel', thermal['thermophysicalTransportModel'])

    @classmethod
    def getFilmMaterial(cls, db=None):
        # FF-0115.  The legacy comparisons below are made on the RAW strings,
        # exactly as before: they ask whether a value is still the shipped
        # default, and that is a question about the stored text, not about the
        # float it converts to.  Only the conversion moved.
        db = _readerDB(db)
        xp = '/models/filmModels/material'
        legacy_xp = '/models/filmModels/isothermal/liquidProperties'

        density_val = _raw(db, xp + '/density')
        legacy_density = _raw(db, legacy_xp + '/density')
        if legacy_density is not None and legacy_density != '1000' and density_val == '1000':
            density_val = legacy_density

        viscosity_val = _raw(db, xp + '/viscosity')
        legacy_viscosity = _raw(db, legacy_xp + '/viscosity')
        if legacy_viscosity is not None and legacy_viscosity != '1e-6' and viscosity_val == '1e-6':
            viscosity_val = legacy_viscosity

        st_val = _raw(db, xp + '/surfaceTension')
        legacy_st = _raw(db, legacy_xp + '/surfaceTension')
        if legacy_st is not None and legacy_st != '0.07' and st_val == '0.07':
            st_val = legacy_st

        return {
            'materialID': _leaf(db, xp + '/materialID', ''),
            'density': _cast(density_val, 1000.0, float, xp + '/density'),
            'viscosity': _cast(viscosity_val, 1e-6, float, xp + '/viscosity'),
            # FF-0094. The unit the number above is in, as the user
            # declared it. `kinematic` when the leaf is absent, which is
            # what _version_59 backfills and what the shipped template
            # carries, so a project that predates the leaf keeps emitting
            # the viscosity it emitted yesterday.
            'viscosityUnit': _leaf(db, xp + '/viscosityUnit', 'kinematic'),
            'surfaceTension': _cast(st_val, 0.07, float, xp + '/surfaceTension'),
            'thermoType_type': _leaf(db, xp + '/thermoType_type', 'heRhoThermo'),
            'thermoType_mixture': _leaf(db, xp + '/thermoType_mixture', 'pureMixture'),
            'thermoType_properties': _leaf(db, xp + '/thermoType_properties', 'liquid'),
            'thermoType_energy': _leaf(
                db, xp + '/thermoType_energy', 'sensibleInternalEnergy'),
            'species': _leaf(db, xp + '/species', 'H2O'),
            'deltaWet': _leaf(db, xp + '/deltaWet', 1e-8, float),
            # R2-fix5 GBCS MA-006: surfaceTensionModelNew.C:37-58 (constant |
            # temperatureDependent); the T field name defaults to T (.C:56).
            'surfaceTensionModel': _leaf(db, xp + '/surfaceTensionModel', 'constant'),
            'surfaceTensionTName': _leaf(db, xp + '/surfaceTensionTName', 'T'),
        }

    @classmethod
    def getFilmSurfaceTensionFunction(cls, db=None):
        """DFX-E12: the stored sigma(T) Function1 of the temperatureDependent
        surface tension (temperatureDependentSurfaceTension.C:56-66), or None."""
        from foamflow.base.function1 import loadFunction1
        return loadFunction1(_readerDB(db), '/models/filmModels/material/surfaceTensionFunction')

    @classmethod
    def setFilmMaterial(cls, material, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmMaterial without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/material'
        # FA-A43-2: keep a migrated project's legacy liquidProperties equal to
        # what is saved, so getFilmMaterial's fallback cannot override a value
        # set back to its default.
        for _k in ('density', 'viscosity', 'surfaceTension'):
            _lxp = '/models/filmModels/isothermal/liquidProperties/' + _k
            if _k in material and db.exists(_lxp):
                db.setValue(_lxp, str(material[_k]))
        if 'materialID' in material:
            db.setValue(xp + '/materialID', material['materialID'])
        if 'surfaceTensionFunction' in material:  # DFX-E12: optional sigma(T) Function1
            from foamflow.base.function1 import storeFunction1
            storeFunction1(db, xp, 'surfaceTensionFunction', material['surfaceTensionFunction'])
        if 'density' in material:
            db.setValue(xp + '/density', str(material['density']))
        if 'viscosity' in material:
            db.setValue(xp + '/viscosity', str(material['viscosity']))
        if 'viscosityUnit' in material:
            db.setValue(xp + '/viscosityUnit', material['viscosityUnit'])
        if 'surfaceTension' in material:
            db.setValue(xp + '/surfaceTension', str(material['surfaceTension']))
        if 'thermoType_type' in material:
            db.setValue(xp + '/thermoType_type', material['thermoType_type'])
        if 'thermoType_mixture' in material:
            db.setValue(xp + '/thermoType_mixture', material['thermoType_mixture'])
        if 'thermoType_properties' in material:
            db.setValue(xp + '/thermoType_properties', material['thermoType_properties'])
        if 'thermoType_energy' in material:
            db.setValue(xp + '/thermoType_energy', material['thermoType_energy'])
        if 'species' in material:
            db.setValue(xp + '/species', material['species'])
        if 'deltaWet' in material:
            db.setValue(xp + '/deltaWet', str(material['deltaWet']))
        for key in ('surfaceTensionModel', 'surfaceTensionTName'):
            if key in material:
                if not db.exists(xp + '/' + key):
                    # optional leaf (xs:all): projects saved before it existed lack it
                    db.addElementFromString(
                        xp, f'<{key} xmlns="https://foamflow.org">{material[key]}</{key}>')
                else:
                    db.setValue(xp + '/' + key, str(material[key]))

    @classmethod
    def getFilmInteractions(cls, db=None):
        # FF-0115.  Four siblings used to go with one unreadable leaf here.
        db = _readerDB(db)
        xp = '/models/filmModels/interactions'

        fct_enabled = _leaf(db, xp + '/filmCloudTransfer/enabled', False, _asBool)
        fct_ejection = _leaf(db, xp + '/filmCloudTransfer/ejectionModel', 'none')
        fct_delta = _leaf(db, xp + '/filmCloudTransfer/deltaStable', 0.0, float)

        result = {
            'filmCloudTransfer': {
                'enabled': fct_enabled,
                'ejectionModel': fct_ejection,
                'deltaStable': fct_delta,
                'targetCloudRegion': _leaf(
                    db, xp + '/filmCloudTransfer/targetCloudRegion', 'cloud'),
                'dCoeff': _leaf(db, xp + '/filmCloudTransfer/dCoeff', 3.3, float),  # DF-08: BrunDripping.C:58
                # SMC-028: optional ejection-model keys (blank = not written,
                # so v13's own default applies). transferOnly writes a bare
                # `filmCloudTransfer { type filmCloudTransfer; }` (no ejection
                # sub-dict, filmCloudTransfer.C:65), which the cloud -> film
                # direction of cylinderVoF needs.
                'transferOnly': _leaf(
                    db, xp + '/filmCloudTransfer/transferOnly', False, _asBool),
                'minParticlesPerParcel': _leaf(
                    db, xp + '/filmCloudTransfer/minParticlesPerParcel', ''),
                'ubarStar': _leaf(db, xp + '/filmCloudTransfer/ubarStar', ''),
                'deltaByR1Min': _leaf(
                    db, xp + '/filmCloudTransfer/deltaByR1Min', ''),
                'patchRadii': _leaf(db, xp + '/filmCloudTransfer/patchRadii', ''),
                'parcelDistribution': _leaf(
                    db, xp + '/filmCloudTransfer/parcelDistribution', ''),
            },
            'filmVoFTransfer': {
                'enabled': _leaf(
                    db, xp + '/filmVoFTransfer/enabled', False, _asBool),
                'targetVoFRegion': _leaf(
                    db, xp + '/filmVoFTransfer/targetVoFRegion', 'fluid'),
                'targetPhase': _leaf(
                    db, xp + '/filmVoFTransfer/targetPhase', 'liquid'),
                'deltaFactorToVoF': _leaf(
                    db, xp + '/filmVoFTransfer/deltaFactorToVoF', 1.0, float),
                'alphaToVoF': _leaf(
                    db, xp + '/filmVoFTransfer/alphaToVoF', 0.5, float),
                'transferRateCoeff': _leaf(
                    db, xp + '/filmVoFTransfer/transferRateCoeff', 0.1, float),
            }
        }
        # Legacy projects stored 0.0/0.0/0.0 (the old template). The old writer
        # emitted `deltaFactor`, which v13 never read, so those zeros never
        # reached the solver: filmVoFTransfer.C:66-74 ran on its own defaults
        # 1.0 / 0.5 / 0.1. An all-zero triple is therefore "unset", not a value.
        fvt = result['filmVoFTransfer']
        if (fvt['deltaFactorToVoF'], fvt['alphaToVoF'], fvt['transferRateCoeff']) == (0.0, 0.0, 0.0):
            fvt['deltaFactorToVoF'], fvt['alphaToVoF'], fvt['transferRateCoeff'] = 1.0, 0.5, 0.1
        return result

    @staticmethod
    def _setFilmLeaf(db, parent, tag, value):
        """Set an optional (xs:all) interaction leaf, creating it when an older
        project does not carry it yet."""
        from xml.sax.saxutils import escape
        path = parent + '/' + tag
        if not db.exists(path):
            db.addElementFromString(
                parent, '<%s xmlns="https://foamflow.org">%s</%s>' % (tag, escape(value), tag))
        else:
            db.setValue(path, value)

    @classmethod
    def setFilmInteractions(cls, interactions, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmInteractions without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/interactions'
        if 'filmCloudTransfer' in interactions:
            fct = interactions['filmCloudTransfer']
            if 'enabled' in fct:
                db.setValue(xp + '/filmCloudTransfer/enabled', 'true' if fct['enabled'] else 'false')
            if 'ejectionModel' in fct:
                db.setValue(xp + '/filmCloudTransfer/ejectionModel', fct['ejectionModel'])
            if 'deltaStable' in fct:
                db.setValue(xp + '/filmCloudTransfer/deltaStable', str(fct['deltaStable']))
            if 'targetCloudRegion' in fct:
                db.setValue(xp + '/filmCloudTransfer/targetCloudRegion', fct['targetCloudRegion'])
            if 'dCoeff' in fct:  # DF-08: a blank is left out (the writer then gives v13's 3.3)
                (cls._setFilmLeaf(db, xp + '/filmCloudTransfer', 'dCoeff', str(fct['dCoeff'])) if str(fct['dCoeff']).strip() else db.exists(xp + '/filmCloudTransfer/dCoeff') and db.removeElement(xp + '/filmCloudTransfer/dCoeff'))
            for _key in ('transferOnly', 'minParticlesPerParcel', 'ubarStar',
                         'deltaByR1Min', 'patchRadii', 'parcelDistribution'):
                if _key in fct:
                    _val = fct[_key]
                    if isinstance(_val, bool):
                        _val = 'true' if _val else 'false'
                    cls._setFilmLeaf(db, xp + '/filmCloudTransfer', _key, str(_val))
        if 'filmVoFTransfer' in interactions:
            fvt = interactions['filmVoFTransfer']
            if 'enabled' in fvt:
                db.setValue(xp + '/filmVoFTransfer/enabled', 'true' if fvt['enabled'] else 'false')
            if 'targetVoFRegion' in fvt:
                db.setValue(xp + '/filmVoFTransfer/targetVoFRegion', fvt['targetVoFRegion'])
            if 'targetPhase' in fvt:
                db.setValue(xp + '/filmVoFTransfer/targetPhase', fvt['targetPhase'])
            if 'deltaFactorToVoF' in fvt:
                db.setValue(xp + '/filmVoFTransfer/deltaFactorToVoF', str(fvt['deltaFactorToVoF']))
            if 'alphaToVoF' in fvt:
                db.setValue(xp + '/filmVoFTransfer/alphaToVoF', str(fvt['alphaToVoF']))
            if 'transferRateCoeff' in fvt:
                db.setValue(xp + '/filmVoFTransfer/transferRateCoeff', str(fvt['transferRateCoeff']))

    @classmethod
    def getFilmMomentumTransport(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xp = '/models/filmModels/momentumTransport'
        try:
            return {
                'simulationType': db.getValue(xp + '/simulationType') or 'laminar',
                'model': db.getValue(xp + '/model') or 'none',
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmMomentumTransport lookup failed: {e}")
            return {
                'simulationType': 'laminar',
                'model': 'none',
            }

    @classmethod
    def setFilmMomentumTransport(cls, mt, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmMomentumTransport without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/momentumTransport'
        if 'simulationType' in mt:
            db.setValue(xp + '/simulationType', mt['simulationType'])
        if 'model' in mt:
            db.setValue(xp + '/model', mt['model'])

    @classmethod
    def getFilmNumerics(cls, db=None):
        # FF-0115.  `maxDeltaT` here is NOT the `maxDeltaT` the open-route
        # class adjudicated: that one is `/runCalculation/runConditions/
        # maxDeltaT`, a different subtree with the same leaf name.
        db = _readerDB(db)
        xp = '/models/filmModels/numerics'
        return {
            'maxCo': _leaf(db, xp + '/maxCo', 1.0, float),
            'maxDeltaT': _leaf(db, xp + '/maxDeltaT', 1.0, float),
            'nOuterCorrectors': _leaf(
                db, xp + '/pimple/nOuterCorrectors', 1, int),
            'nCorrectors': _leaf(db, xp + '/pimple/nCorrectors', 1, int),
            'nNonOrthogonalCorrectors': _leaf(
                db, xp + '/pimple/nNonOrthogonalCorrectors', 0, int),
            'schemes': _leaf(db, xp + '/schemes', ''),
            'solution': _leaf(db, xp + '/solution', ''),
            'relaxation': cls._getFilmRelaxation(db, xp + '/relaxation'),
        }

    @classmethod
    def setFilmNumerics(cls, numerics, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmNumerics without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/numerics'
        if 'maxCo' in numerics:
            db.setValue(xp + '/maxCo', str(numerics['maxCo']))
        if 'maxDeltaT' in numerics:
            db.setValue(xp + '/maxDeltaT', str(numerics['maxDeltaT']))
        if 'nOuterCorrectors' in numerics:
            db.setValue(xp + '/pimple/nOuterCorrectors', str(numerics['nOuterCorrectors']))
        if 'nCorrectors' in numerics:
            db.setValue(xp + '/pimple/nCorrectors', str(numerics['nCorrectors']))
        if 'nNonOrthogonalCorrectors' in numerics:
            db.setValue(xp + '/pimple/nNonOrthogonalCorrectors', str(numerics['nNonOrthogonalCorrectors']))
        if 'schemes' in numerics:
            db.setValue(xp + '/schemes', numerics['schemes'])
        if 'solution' in numerics:
            db.setValue(xp + '/solution', numerics['solution'])
        if 'relaxation' in numerics:
            cls._setFilmRelaxation(db, xp, numerics['relaxation'])

    @classmethod
    def getFilmBoundary(cls, bcid, db=None):
        if db is None:
            db = coredb.CoreDB()
        from foamflow.coredb.boundary_db import BoundaryDB
        xpath = BoundaryDB.getXPath(bcid) + '/film'

        def text(relpath, default=''):
            try:
                return db.getValue(xpath + '/' + relpath) or default
            except (LookupError, ValueError, TypeError) as e:
                logger.debug(f"FilmBoundary '{relpath}' lookup failed: {e}")
                return default

        def number(relpath, default=0.0):
            try:
                return float(db.getValue(xpath + '/' + relpath) or default)
            except (LookupError, ValueError, TypeError) as e:
                logger.debug(f"FilmBoundary '{relpath}' lookup failed: {e}")
                return default

        def vector(relpath):
            return {
                'x': number(relpath + '/x', 0.0),
                'y': number(relpath + '/y', 0.0),
                'z': number(relpath + '/z', 0.0),
            }

        return {
            'delta': text('delta', 'zeroGradient'),
            'deltaValue': number('deltaValue', 1e-4),
            'deltaFluctuationScale': number('deltaFluctuationScale', 0.05),
            'deltaAlpha': number('deltaAlpha', 0.1),
            'U': text('U', 'noSlip'),
            'UValue': vector('UValue'),
            'p': text('p', 'zeroGradient'),
            'T': text('T', 'zeroGradient'),
            'TValue': number('TValue', 300.0),
            'contactAngle': number('contactAngle', 90.0),
            'contactAngleModel': text('contactAngleModel', 'constant'),
            'advancingContactAngle': number('advancingContactAngle', 90.0),
            'recedingContactAngle': number('recedingContactAngle', 90.0),
            'gTheta': number('gTheta', 0.1),
            'surfaceVelocity': vector('surfaceVelocity'),
            # MA-31: filmSurfaceVelocity Cs (filmSurfaceVelocityFvPatchVectorField.C:42, default 0)
            'surfaceVelocityCs': number('surfaceVelocityCs', 0.0),
            # R2-fix5 GBCS MA-005: dynamicContactAngle.C:46 (uTheta) and
            # temperatureDependentContactAngle.C:54 (T field name, default T)
            'uTheta': number('uTheta', 1.0),
            'contactAngleTName': text('contactAngleTName', 'T'),
            'contactAngleTable': text('contactAngleTable', ''),
        }

    @classmethod
    def _ensureFilmBoundaryNodes(cls, db, boundary_xpath):
        ns = 'https://foamflow.org'

        def add(parent, xml):
            db.addElementFromString(parent, xml.replace('<ns>', ns))

        film_xpath = boundary_xpath + '/film'
        if not db.exists(film_xpath):
            add(boundary_xpath, '''<film xmlns="<ns>">
                <delta>zeroGradient</delta>
                <deltaValue>1e-4</deltaValue>
                <deltaFluctuationScale>0.05</deltaFluctuationScale>
                <deltaAlpha>0.1</deltaAlpha>
                <U>noSlip</U>
                <UValue><x>0</x><y>0</y><z>0</z></UValue>
                <p>zeroGradient</p>
                <T>zeroGradient</T>
                <TValue>300</TValue>
                <contactAngle>90.0</contactAngle>
                <contactAngleModel>constant</contactAngleModel>
                <advancingContactAngle>90.0</advancingContactAngle>
                <recedingContactAngle>90.0</recedingContactAngle>
                <gTheta>0.1</gTheta>
                <surfaceVelocity><x>0</x><y>0</y><z>0</z></surfaceVelocity>
                <uTheta>1</uTheta>
                <contactAngleTName>T</contactAngleTName>
            </film>''')
            return

        scalar_defaults = {
            'delta': 'zeroGradient',
            'deltaValue': '1e-4',
            'deltaFluctuationScale': '0.05',
            'deltaAlpha': '0.1',
            'U': 'noSlip',
            'p': 'zeroGradient',
            'T': 'zeroGradient',
            'TValue': '300',
            'contactAngle': '90.0',
            'contactAngleModel': 'constant',
            'advancingContactAngle': '90.0',
            'recedingContactAngle': '90.0',
            'gTheta': '0.1',
            'uTheta': '1',
            'contactAngleTName': 'T',
            'contactAngleTable': '',
        }
        for name, default in scalar_defaults.items():
            if not db.exists(film_xpath + '/' + name):
                add(film_xpath, f'<{name} xmlns="<ns>">{default}</{name}>')

        for name in ('UValue', 'surfaceVelocity'):
            vector_xpath = film_xpath + '/' + name
            if not db.exists(vector_xpath):
                add(film_xpath, f'<{name} xmlns="<ns>"><x>0</x><y>0</y><z>0</z></{name}>')
            else:
                for axis in ('x', 'y', 'z'):
                    if not db.exists(vector_xpath + '/' + axis):
                        add(vector_xpath, f'<{axis} xmlns="<ns>">0</{axis}>')

    @classmethod
    def setFilmBoundary(cls, bcid, data, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmBoundary without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        from foamflow.coredb.boundary_db import BoundaryDB
        boundary_xpath = BoundaryDB.getXPath(bcid)
        cls._ensureFilmBoundaryNodes(db, boundary_xpath)
        xpath = boundary_xpath + '/film'
        if 'delta' in data:
            db.setValue(xpath + '/delta', data['delta'])
        if 'deltaValue' in data:
            db.setValue(xpath + '/deltaValue', str(data['deltaValue']))
        if 'deltaFluctuationScale' in data:
            db.setValue(xpath + '/deltaFluctuationScale', str(data['deltaFluctuationScale']))
        if 'deltaAlpha' in data:
            db.setValue(xpath + '/deltaAlpha', str(data['deltaAlpha']))
        if 'U' in data:
            db.setValue(xpath + '/U', data['U'])
        if 'UValue' in data:
            uv = data['UValue']
            db.setValue(xpath + '/UValue/x', str(uv.get('x', 0.0)))
            db.setValue(xpath + '/UValue/y', str(uv.get('y', 0.0)))
            db.setValue(xpath + '/UValue/z', str(uv.get('z', 0.0)))
        if 'p' in data:
            db.setValue(xpath + '/p', data['p'])
        if 'T' in data:
            db.setValue(xpath + '/T', data['T'])
        if 'TValue' in data:
            db.setValue(xpath + '/TValue', str(data['TValue']))
        if 'contactAngle' in data:
            db.setValue(xpath + '/contactAngle', str(data['contactAngle']))
        if 'contactAngleModel' in data:
            db.setValue(xpath + '/contactAngleModel', data['contactAngleModel'])
        if 'advancingContactAngle' in data:
            db.setValue(xpath + '/advancingContactAngle', str(data['advancingContactAngle']))
        if 'recedingContactAngle' in data:
            db.setValue(xpath + '/recedingContactAngle', str(data['recedingContactAngle']))
        if 'gTheta' in data:
            db.setValue(xpath + '/gTheta', str(data['gTheta']))
        if 'uTheta' in data:
            db.setValue(xpath + '/uTheta', str(data['uTheta']))
        if 'contactAngleTName' in data:
            db.setValue(xpath + '/contactAngleTName', data['contactAngleTName'])
        if 'contactAngleTable' in data:
            db.setValue(xpath + '/contactAngleTable', data['contactAngleTable'])
        if 'surfaceVelocity' in data:
            sv = data['surfaceVelocity']
            db.setValue(xpath + '/surfaceVelocity/x', str(sv.get('x', 0.0)))
            db.setValue(xpath + '/surfaceVelocity/y', str(sv.get('y', 0.0)))
            db.setValue(xpath + '/surfaceVelocity/z', str(sv.get('z', 0.0)))
        if 'surfaceVelocityCs' in data:
            # optional leaf (MA-31): created on demand, absent == the v13 default 0
            if not db.exists(xpath + '/surfaceVelocityCs'):
                if float(data['surfaceVelocityCs'] or 0.0) != 0.0:
                    db.addElementFromString(
                        xpath, '<surfaceVelocityCs xmlns="https://foamflow.org">%s</surfaceVelocityCs>'
                        % data['surfaceVelocityCs'])
            else:
                db.setValue(xpath + '/surfaceVelocityCs', str(data['surfaceVelocityCs']))

    # FF-0095. The Film numerics table's Relaxation column, one optional leaf
    # per row under `numerics/relaxation`. A project saved before the block
    # existed has none, reads `{}`, and the fvSolution writer keeps its
    # historical factors for every row that is absent.
    FILM_RELAXATION_ROWS = ('delta', 'U', 'p', 'T')

    @classmethod
    def _getFilmRelaxation(cls, db, xp):
        stored = {}
        for var in cls.FILM_RELAXATION_ROWS:
            value = _leaf(db, f'{xp}/{var}', None, float)
            if value is not None:
                stored[var] = value
        return stored

    @classmethod
    def _setFilmRelaxation(cls, db, numericsXp, relaxation):
        """Write each row given; an empty value removes that row's leaf.

        The block is created on demand, so an older project that never had it
        gains it on the first save instead of refusing the write.
        """
        xp = numericsXp + '/relaxation'
        for var, value in relaxation.items():
            if var not in cls.FILM_RELAXATION_ROWS:
                raise KeyError(f'no film relaxation row named {var!r}')
            text = str(value).strip() if value is not None else ''
            leaf = f'{xp}/{var}'
            if not text:
                if db.exists(leaf):
                    db.removeElement(leaf)
                continue
            if not db.exists(xp):
                db.addElementFromString(
                    numericsXp,
                    '<relaxation xmlns="https://foamflow.org"/>')
            created = not db.exists(leaf)
            if created:
                # A valid placeholder, so the schema check inside the insert
                # passes; `setValue` then validates the user's text and a
                # refused value takes the new leaf back out with it.
                db.addElementFromString(
                    xp, f'<{var} xmlns="https://foamflow.org">1</{var}>')
            try:
                db.setValue(leaf, text)
            except Exception:
                if created:
                    db.removeElement(leaf)
                raise


# Solar load: only what the case writers carry out is kept (2026-11-13).
#
# The solar flux reaches the solver through the wall conditions of P1 (G) and
# viewFactor (qr). OpenFOAM v13's fvDOM wall condition reads no external flux,
# so with fvDOM (or opaqueSolid, or radiation off) there is no solar load: the
# dialog does not show the Solar Load tab there, and a project saved earlier
# with the box ticked reads as "not enabled". Likewise the dialog offers the
# shadowing methods None and Fast Projected only. A project saved earlier with
# the old `meshRayTracing` token (which never traced a ray) reads as Fast
# Projected, the one method that computes shadows; an old `fvDOM` target mode
# reads as Auto. The schema keeps both old tokens so those projects still open.
SOLAR_LOAD_MODELS = (RadiationModel.P1, RadiationModel.VIEW_FACTOR)
# FA-A75 (2026-11-14): the solar heat reaches the solver one of two ways, the
# user's choice. 'wallHeatSource': the absorbed flux is written on the wall's
# temperature condition (externalTemperature q, coupledTemperature qs), with any
# radiation model or none. 'viewFactor': qro = -incident flux on the qr
# condition, viewFactor model only. The solar load itself is no longer tied to
# SOLAR_LOAD_MODELS.
SOLAR_HEAT_ROUTES = ('wallHeatSource', 'viewFactor')
_SOLAR_OPTIONAL_LEAVES = ('heatRoute', 'northVector', 'upVector', 'fluidSidePatches',
                          'followSun', 'sunUpdateInterval')
SOLAR_SHADOWING_METHODS = ('off', 'fastProjected')
SOLAR_TARGET_MODES = ('auto', 'viewFactor', 'P1')


def _carriesSolarLoad(model):
    return model in SOLAR_LOAD_MODELS


def _supportedSolarHeatRoute(value):
    return value if value in SOLAR_HEAT_ROUTES else 'wallHeatSource'


def _supportedSolarShadowing(value):
    return value if value in SOLAR_SHADOWING_METHODS else 'fastProjected'


def _supportedSolarTargetMode(value):
    return value if value in SOLAR_TARGET_MODES else 'auto'


# GAP-V05-10/12..22: the leaves of /models/fvModels/wallBoiling the writer reads
# (defined at the end of the module so no cited line above moves).
WALL_BOILING_KEYS = (
    'model', 'phase', 'phases', 'energySemiImplicit',
    'saturationTemperature/type', 'saturationTemperature/value',
    'saturationTemperature/A', 'saturationTemperature/B', 'saturationTemperature/C',
    'saturationTemperature/coefficients', 'saturationTemperature/values',
    'partitioningModel', 'alphaCrit', 'alphaLiquid0', 'alphaLiquid1',
    'nucleationSiteModel', 'Cn', 'NRef', 'deltaTRef',
    'departureDiameterModel', 'dRef', 'dMax', 'dMin', 'phi',
    'departureFrequencyModel', 'Cf',
    'tolerance', 'useLiquidTemperatureWallFunction', 'Prt', 'bubbleWaitingTimeRatio')


# GAP-V05-5/7/8/9/11: the leaves of the structured multiphaseEuler fvModel groups
# (/models/fvModels/<v13 type>) the writer reads.
EULER_FV_MODEL_KEYS = {
    'reactionDrivenPhaseChange': ('phases', 'species', 'energySemiImplicit'),
    'homogeneousCondensation': ('phases', 'specie', 'energySemiImplicit', 'pSatType', 'pSatValue', 'A', 'B', 'C'),
    'homogeneousLiquidPhaseSeparation': ('phases', 'specie', 'energySemiImplicit', 'solubilityType', 'solubilityValue', 'solubilityValues'),
    'KochFriedlanderSintering': ('populationBalance', 'Cs', 'n', 'm', 'Ta', 'dpMin'),
    'interfaceTurbulenceDamping': ('phase', 'delta', 'C2', 'betaStar', 'beta'),
}


# SOLAR-D1 (user decision, 15 Nov 2026): a project saved before the correction
# wave keeps its old solar behaviour. The template and every save from the
# radiation dialog write solarLoad/heatRoute; a pre-wave project never has it.
# Such a project keeps the pre-wave rules (cde787f9 models_db.py:389 and the
# qr writer): solar only with P1 or viewFactor, and a viewFactor project on
# the qro route. Nothing is rewritten on reading. (Kept at the end of the file
# so the register's line citations above do not move.)
def _solarSavedBeforeHeatRoute(db, radiation_xpath):
    xp = radiation_xpath + '/solarLoad'
    return db.exists(xp) and not db.exists(xp + '/heatRoute')


def _solarPreWaveHeatRoute(db, models):
    if (_solarSavedBeforeHeatRoute(db, models.RADIATION_MODELS_XPATH)
            and models.getRadiationModel(db) == RadiationModel.VIEW_FACTOR):
        return 'viewFactor'
    return 'wallHeatSource'


# FF-0790 (appended so no cited line moves, FF-H712): the coefficientPhaseChange species
# (`<phaseChange><species>`, '' = none written).
_getConstantFvModels_before_ff0790 = ModelsDB.getConstantFvModels.__func__


def _getConstantFvModels_ff0790(cls, db=None):
    settings = _getConstantFvModels_before_ff0790(cls, db)
    db = db or coredb.CoreDB()
    path = cls.MODELS_XPATH + '/fvModels/phaseChange/species'
    species = ''
    try:
        if db.exists(path):
            species = (db.getValue(path) or '').strip()
    except Exception:  # noqa: BLE001 - an unreadable leaf is no species
        species = ''
    if isinstance(settings.get('phaseChange'), dict):
        settings['phaseChange']['species'] = species
    return settings


ModelsDB.getConstantFvModels = classmethod(_getConstantFvModels_ff0790)


# ---- MRMP / FF-0841: case-level ("any region") multiphase queries ---------------------------------------
# The multiphase model is stored per region (RegionDB.getMultiphaseModel(rname)). A case-level question --
# maxAlphaCo in the root controlDict, the flow type lock, the material / energy / radiation / turbulence
# pages, the Models summary -- asks over every region. Appended so no register-cited line moves.

def _mrmpDB(db):
    return db if db is not None else coredb.CoreDB()


def _anyMultiphaseRegion(db=None) -> bool:
    from foamflow.coredb.region_db import RegionDB
    return bool(RegionDB.multiphaseRegions(db))


def _multiphaseModelsInCase(db=None) -> set:
    """The multiphase models the regions of the case run (OFF not included)."""
    from foamflow.coredb.region_db import RegionDB
    db = _mrmpDB(db)
    return {RegionDB.getMultiphaseModel(r, db) for r in RegionDB.multiphaseRegions(db)}


def _anyEulerEulerRegion(db=None) -> bool:
    return MultiphaseModel.EULER_EULER in _multiphaseModelsInCase(db)


def _anyVoFSolverRegion(db=None) -> bool:
    """Some region runs a module derived from VoFSolver, whose maxDeltaT() reads maxAlphaCo from the ROOT
    system/controlDict with lookup (no default): OpenFOAM-13 applications/modules/VoFSolver/VoFSolver.C:
    183-196; the module set is region_solver_rule.VOF_SOLVER_MODULES."""
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.region_solver_rule import VOF_SOLVER_MODULES, region_solver_module
    db = _mrmpDB(db)
    return any(region_solver_module(r, db) in VOF_SOLVER_MODULES for r in RegionDB.multiphaseRegions(db))


ModelsDB.anyMultiphaseRegion = classmethod(lambda cls, db=None: _anyMultiphaseRegion(db))
ModelsDB.multiphaseModelsInCase = classmethod(lambda cls, db=None: _multiphaseModelsInCase(db))
ModelsDB.anyEulerEulerRegion = classmethod(lambda cls, db=None: _anyEulerEulerRegion(db))
ModelsDB.anyVoFSolverRegion = classmethod(lambda cls, db=None: _anyVoFSolverRegion(db))


# --------------------------------------------------------------------------- DF-02 / DF-03 (GW.6 gap, owner yes 2026-12-07)
# fvDOM maxIter defaults to 50 and tolerance to 0 in OpenFOAM 13 (src/radiationModels/radiationModels/fvDOM/
# fvDOM.C:297-305); a call that omits them stores those, not 10 / 1e-3. Appended so no cited line moves.
_setFvDOMParams_before_df02 = ModelsDB.setFvDOMParams.__func__


def _setFvDOMParams_df02(cls, nPhi=2, nTheta=2, maxIter=50, tolerance=0, db=None):
    return _setFvDOMParams_before_df02(cls, nPhi=nPhi, nTheta=nTheta, maxIter=maxIter, tolerance=tolerance, db=db)


_setFvDOMParams_df02.before_df02 = _setFvDOMParams_before_df02  # not __wrapped__: inspect.signature would show the old defaults
ModelsDB.setFvDOMParams = classmethod(_setFvDOMParams_df02)
