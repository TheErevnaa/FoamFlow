import logging
from enum import Enum

from foamflow.coredb import coredb

logger = logging.getLogger(__name__)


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
    MULTIPHASE_MODELS_XPATH = '/models/multiphaseModels'
    SPECIES_MODELS_XPATH    = '/models/speciesModels'
    ENERGY_MODELS_XPATH     = '/models/energyModels'
    RADIATION_MODELS_XPATH  = '/models/radiationModels'
    DYNAMIC_MESH_XPATH      = '/models/dynamicMesh'

    @classmethod
    def getMultiphaseModel(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        return MultiphaseModel(db.getValue(ModelsDB.MULTIPHASE_MODELS_XPATH + '/model'))

    @classmethod
    def setMultiphaseModel(cls, model, db=None):
        if db is None:
            import warnings
            warnings.warn("setMultiphaseModel without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        if isinstance(model, MultiphaseModel):
            val = model.value
        else:
            val = str(model)
        db.setValue(cls.MULTIPHASE_MODELS_XPATH + '/model', val)

    @classmethod
    def isMultiphaseModelOn(cls, db=None):
        return cls.getMultiphaseModel(db) != MultiphaseModel.OFF

    @classmethod
    def isEulerEulerModel(cls, db=None):
        return cls.getMultiphaseModel(db) == MultiphaseModel.EULER_EULER

    @classmethod
    def isCompressibleVoF(cls, db=None):
        if cls.getMultiphaseModel(db) == MultiphaseModel.COMPRESSIBLE_VOF:
            return True
        # The GUI multiphase model dropdown stays 'volumeOfFluid'; the solver is
        # routed to compressibleVoF purely by the general compressible flowType
        # (see CapabilityRegistry.resolve_solver: volumeOfFluid + compressible
        # -> compressible_vof). Predicates that only read /model miss this and
        # mis-route per-family behaviour — e.g. the limitTemperature fvConstraint
        # that fatals on the per-phase-only thermo of compressibleVoF
        # (physicalProperties.<phase>), crashing cases 40/44-48.
        if cls.getMultiphaseModel(db) == MultiphaseModel.VOLUME_OF_FLUID:
            from foamflow.coredb.general_db import GeneralDB
            try:
                return GeneralDB.isCompressible()
            except (LookupError, ValueError, TypeError):
                return False
        return False

    @classmethod
    def isDriftFlux(cls, db=None):
        return cls.getMultiphaseModel(db) == MultiphaseModel.DRIFT_FLUX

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
                'maxIter': int(db.getValue(xpath + '/maxIter') or 10),
                'tolerance': float(db.getValue(xpath + '/tolerance') or 1e-3),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FvDOMParams lookup failed: {e}")
            return {'nPhi': 2, 'nTheta': 2, 'maxIter': 10, 'tolerance': 1e-3}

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
                'absorptivity': float(db.getValue(xpath + '/constant/absorptivity') or 0.5),
                'emissivity': float(db.getValue(xpath + '/constant/emissivity') or 0.5),
                'E': float(db.getValue(xpath + '/constant/E') or 0.0),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"AbsorptionParams lookup failed: {e}")
            return {'model': 'none', 'absorptivity': 0.5, 'emissivity': 0.5, 'E': 0.0}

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
                'sigma': float(db.getValue(cls.RADIATION_MODELS_XPATH + '/scatter/constant/sigma') or 0.0),
                # C is minOccurs=0, so a project saved before it existed has no
                # element at all; treat that as isotropic rather than raising.
                'C': cls._scatterC(db),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"ScatterModel lookup failed: {e}")
            return {'model': 'none', 'sigma': 0.0, 'C': 0.0}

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
            return db.getValue(cls.RADIATION_MODELS_XPATH + '/solarLoad/enabled') == 'true'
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
                'targetMode': get_val('targetMode', 'auto'),
                'sunMode': get_val('sunMode', 'constantVector'),
                'shadowingMethod': get_val('shadowingMethod', 'fastProjected'),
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
                'surfaceProperties': get_val('surfaceProperties', ''),
                'reportOptions': get_val('reportOptions', ''),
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
                'surfaceProperties': '',
                'reportOptions': '',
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
            'occluderPatches', 'selfShadowing'
        ]
        
        for k in allowed_keys:
            path = xp + '/' + k
            if not db.exists(path):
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
                'rawDict': get_val('agglomeration/rawDict', ''),
                'runFaceAgglomerate': get_val('preprocess/runFaceAgglomerate', 'false') == 'true',
                'runViewFactorsGen': get_val('preprocess/runViewFactorsGen', 'false') == 'true',
                'reuseExisting': get_val('preprocess/reuseExisting', 'false') == 'true',
                'artifacts': get_val('artifacts', ''),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"ViewFactorParams lookup failed: {e}")
            return {
                'enabledPatches': '',
                'smoothing': False,
                'constantEmissivity': True,
                'dictMode': 'auto',
                'rawDict': '',
                'runFaceAgglomerate': False,
                'runViewFactorsGen': False,
                'reuseExisting': False,
                'artifacts': '',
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
            
        if not db.exists(xp + '/agglomeration/rawDict'):
            db.addElementFromString(xp + '/agglomeration', '<rawDict xmlns="https://foamflow.org"/>')
        if 'rawDict' in params:
            db.setValue(xp + '/agglomeration/rawDict', params['rawDict'])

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
            },
            'interRegionHeatTransfer': {
                'enabled': enabled('interRegionHeatTransfer'),
                'nbrRegion': text('interRegionHeatTransfer/nbrRegion', ''),
                'master': text('interRegionHeatTransfer/master', 'false'),
                'interpolationMethod': text('interRegionHeatTransfer/interpolationMethod', 'intersection'),
                'semiImplicit': text('interRegionHeatTransfer/semiImplicit', 'false'),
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
                'rhoRef': text('rotorDisk/rhoRef', '1000'),
                'rhoInf': text('rotorDisk/rhoInf', '1'),
                'blade': text('rotorDisk/blade', ''),
                'profiles': text('rotorDisk/profiles', ''),
            },
            'phaseTurbulenceStabilisation': {
                'enabled': enabled('phaseTurbulenceStabilisation'),
                'alphaInversion': text('phaseTurbulenceStabilisation/alphaInversion', '0.1'),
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
                'saturationValue': text('phaseChange/saturationTemperature/value', '372.76'),
                # massDiffusion-only: a YAML list of interface-composition entries
                # [{frame, type, species, Le, pSat|k}, ...] plus the diffusive block.
                'interfaceComposition': text('phaseChange/interfaceComposition', ''),
                'diffusiveBlending': text('phaseChange/diffusiveBlending', 'heatAndDiffusiveMassTransfer'),
                'diffusiveCorrelation': text('phaseChange/diffusiveCorrelation', 'Frossling'),
                'diffusiveLe': text('phaseChange/diffusiveLe', '1.0'),
            },
            # Verbatim OpenFOAM dictionary fragment merged into constant/fvModels
            # (expert escape hatch — same concept as radiation expertRaw).
            'expertRaw': text('expertRaw', ''),
            # Structured wall-boiling fvModels stack (wallBoiling family + boilingBed):
            # a YAML list of typed fvModels (heatTransferLimitedPhaseChange with a
            # function1-table saturation, wallBoiling / phaseSurfaceBoiling with the
            # 4 nested physics sub-models, semiImplicitSource). Replaces the expertRaw
            # wall-boiling blob.
            'wallBoilingModels': text('wallBoilingModels', ''),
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
    def getFilmParams(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        try:
            return {
                'enabled': db.getValue('/models/filmModels/enabled') == 'true',
                'solverModule': db.getValue('/models/filmModels/solverModule') or 'isothermalFilm',
                'couplingMode': db.getValue('/models/filmModels/couplingMode') or 'standalone',
                'filmRegionName': db.getValue('/models/filmModels/filmRegionName') or 'film',
                'primaryRegionName': db.getValue('/models/filmModels/primaryRegionName') or 'fluid',
                'sourcePatches': db.getValue('/models/filmModels/region/sourcePatches') or '',
                'filmWallPatches': db.getValue('/models/filmModels/region/filmWallPatches') or '',
                'filmSurfacePatches': db.getValue('/models/filmModels/region/filmSurfacePatches') or '',
                'meshMode': db.getValue('/models/filmModels/region/meshMode') or 'existing',
                'extrudeModel': db.getValue('/models/filmModels/region/extrudeModel') or 'linearNormal',
                'nLayers': int(db.getValue('/models/filmModels/region/nLayers') or 1),
                'thickness': float(db.getValue('/models/filmModels/region/thickness') or 1e-4),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmParams lookup failed: {e}")
            return {
                'enabled': False,
                'solverModule': 'isothermalFilm',
                'couplingMode': 'standalone',
                'filmRegionName': 'film',
                'primaryRegionName': 'fluid',
                'sourcePatches': '',
                'filmWallPatches': '',
                'filmSurfacePatches': '',
                'meshMode': 'existing',
                'extrudeModel': 'linearNormal',
                'nLayers': 1,
                'thickness': 1e-4,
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
        if 'solverModule' in params:
            db.setValue(xp + '/solverModule', params['solverModule'])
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

    @classmethod
    def getFilmFields(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xp = '/models/filmModels/fields'
        try:
            return {
                'delta': float(db.getValue(xp + '/delta') or 1e-4),
                'U': {
                    'x': float(db.getValue(xp + '/U/x') or 0.0),
                    'y': float(db.getValue(xp + '/U/y') or 0.0),
                    'z': float(db.getValue(xp + '/U/z') or 0.0),
                },
                'p': float(db.getValue(xp + '/p') or 0.0),
                'alpha': float(db.getValue(xp + '/alpha') or 1.0),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmFields lookup failed: {e}")
            return {
                'delta': 1e-4,
                'U': {'x': 0.0, 'y': 0.0, 'z': 0.0},
                'p': 0.0,
                'alpha': 1.0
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
        if db is None:
            db = coredb.CoreDB()
        xp = '/models/filmModels/thermal'
        try:
            return {
                'enabled': db.getValue(xp + '/enabled') == 'true',
                'temperature': float(db.getValue(xp + '/temperature') or 300.0),
                'thermophysicalTransportModel': db.getValue(xp + '/thermophysicalTransportModel') or 'none',
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmThermal lookup failed: {e}")
            return {
                'enabled': False,
                'temperature': 300.0,
                'thermophysicalTransportModel': 'none'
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
        if db is None:
            db = coredb.CoreDB()
        xp = '/models/filmModels/material'
        legacy_xp = '/models/filmModels/isothermal/liquidProperties'
        try:
            density_val = db.getValue(xp + '/density')
            legacy_density = db.getValue(legacy_xp + '/density')
            if legacy_density is not None and legacy_density != '1000' and density_val == '1000':
                density_val = legacy_density
            
            viscosity_val = db.getValue(xp + '/viscosity')
            legacy_viscosity = db.getValue(legacy_xp + '/viscosity')
            if legacy_viscosity is not None and legacy_viscosity != '1e-6' and viscosity_val == '1e-6':
                viscosity_val = legacy_viscosity
                
            st_val = db.getValue(xp + '/surfaceTension')
            legacy_st = db.getValue(legacy_xp + '/surfaceTension')
            if legacy_st is not None and legacy_st != '0.07' and st_val == '0.07':
                st_val = legacy_st

            return {
                'materialID': db.getValue(xp + '/materialID') or '',
                'density': float(density_val or 1000.0),
                'viscosity': float(viscosity_val or 1e-6),
                'surfaceTension': float(st_val or 0.07),
                'thermoType_type': db.getValue(xp + '/thermoType_type') or 'heRhoThermo',
                'thermoType_mixture': db.getValue(xp + '/thermoType_mixture') or 'pureMixture',
                'thermoType_properties': db.getValue(xp + '/thermoType_properties') or 'liquid',
                'thermoType_energy': db.getValue(xp + '/thermoType_energy') or 'sensibleInternalEnergy',
                'species': db.getValue(xp + '/species') or 'H2O',
                'deltaWet': float(db.getValue(xp + '/deltaWet') or 1e-8),
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmMaterial lookup failed: {e}")
            return {
                'materialID': '',
                'density': 1000.0,
                'viscosity': 1e-6,
                'surfaceTension': 0.07,
                'thermoType_type': 'heRhoThermo',
                'thermoType_mixture': 'pureMixture',
                'thermoType_properties': 'liquid',
                'thermoType_energy': 'sensibleInternalEnergy',
                'species': 'H2O',
                'deltaWet': 1e-8
            }

    @classmethod
    def setFilmMaterial(cls, material, db=None):
        if db is None:
            import warnings
            warnings.warn("setFilmMaterial without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xp = '/models/filmModels/material'
        if 'materialID' in material:
            db.setValue(xp + '/materialID', material['materialID'])
        if 'density' in material:
            db.setValue(xp + '/density', str(material['density']))
        if 'viscosity' in material:
            db.setValue(xp + '/viscosity', str(material['viscosity']))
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

    @classmethod
    def getFilmInteractions(cls, db=None):
        if db is None:
            db = coredb.CoreDB()
        xp = '/models/filmModels/interactions'
        legacy_xp = '/models/filmModels/isothermal/ejection'
        try:
            fct_enabled = db.getValue(xp + '/filmCloudTransfer/enabled') == 'true'
            fct_ejection = db.getValue(xp + '/filmCloudTransfer/ejectionModel') or 'none'
            fct_delta = float(db.getValue(xp + '/filmCloudTransfer/deltaStable') or 0.0)
            
            # Legacy fallback
            legacy_model = db.getValue(legacy_xp + '/model')
            if not fct_enabled and legacy_model and legacy_model not in ('none', 'standard'):
                fct_enabled = True
                fct_ejection = legacy_model
                legacy_delta = db.getValue(legacy_xp + '/deltaStable')
                if legacy_delta:
                    fct_delta = float(legacy_delta)

            return {
                'filmCloudTransfer': {
                    'enabled': fct_enabled,
                    'ejectionModel': fct_ejection,
                    'deltaStable': fct_delta,
                    'targetCloudRegion': db.getValue(xp + '/filmCloudTransfer/targetCloudRegion') or 'cloud',
                    'dCoeff': float(db.getValue(xp + '/filmCloudTransfer/dCoeff') or 0.0),
                },
                'filmVoFTransfer': {
                    'enabled': db.getValue(xp + '/filmVoFTransfer/enabled') == 'true',
                    'targetVoFRegion': db.getValue(xp + '/filmVoFTransfer/targetVoFRegion') or 'fluid',
                    'targetPhase': db.getValue(xp + '/filmVoFTransfer/targetPhase') or 'liquid',
                    'deltaFactorToVoF': float(db.getValue(xp + '/filmVoFTransfer/deltaFactorToVoF') or 0.0),
                    'alphaToVoF': float(db.getValue(xp + '/filmVoFTransfer/alphaToVoF') or 0.0),
                    'transferRateCoeff': float(db.getValue(xp + '/filmVoFTransfer/transferRateCoeff') or 0.0),
                }
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmInteractions lookup failed: {e}")
            return {
                'filmCloudTransfer': {
                    'enabled': False,
                    'ejectionModel': 'none',
                    'deltaStable': 0.0,
                    'targetCloudRegion': 'cloud',
                    'dCoeff': 0.0,
                },
                'filmVoFTransfer': {
                    'enabled': False,
                    'targetVoFRegion': 'fluid',
                    'targetPhase': 'liquid',
                    'deltaFactorToVoF': 0.0,
                    'alphaToVoF': 0.0,
                    'transferRateCoeff': 0.0,
                }
            }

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
            if 'dCoeff' in fct:
                db.setValue(xp + '/filmCloudTransfer/dCoeff', str(fct['dCoeff']))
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
        if db is None:
            db = coredb.CoreDB()
        xp = '/models/filmModels/numerics'
        try:
            return {
                'maxCo': float(db.getValue(xp + '/maxCo') or 1.0),
                'maxDeltaT': float(db.getValue(xp + '/maxDeltaT') or 1.0),
                'nOuterCorrectors': int(db.getValue(xp + '/pimple/nOuterCorrectors') or 1),
                'nCorrectors': int(db.getValue(xp + '/pimple/nCorrectors') or 1),
                'nNonOrthogonalCorrectors': int(db.getValue(xp + '/pimple/nNonOrthogonalCorrectors') or 0),
                'schemes': db.getValue(xp + '/schemes') or '',
                'solution': db.getValue(xp + '/solution') or '',
            }
        except (LookupError, ValueError, TypeError) as e:
            logger.debug(f"FilmNumerics lookup failed: {e}")
            return {
                'maxCo': 1.0,
                'maxDeltaT': 1.0,
                'nOuterCorrectors': 1,
                'nCorrectors': 1,
                'nNonOrthogonalCorrectors': 0,
                'schemes': '',
                'solution': '',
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
            'neighborRegion': text('neighborRegion', ''),
            'neighborPatch': text('neighborPatch', ''),
            'surfaceVelocity': vector('surfaceVelocity'),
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
                <neighborRegion></neighborRegion>
                <neighborPatch></neighborPatch>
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
            'neighborRegion': '',
            'neighborPatch': '',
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
        if 'neighborRegion' in data:
            db.setValue(xpath + '/neighborRegion', data['neighborRegion'])
        if 'neighborPatch' in data:
            db.setValue(xpath + '/neighborPatch', data['neighborPatch'])
        if 'surfaceVelocity' in data:
            sv = data['surfaceVelocity']
            db.setValue(xpath + '/surfaceVelocity/x', str(sv.get('x', 0.0)))
            db.setValue(xpath + '/surfaceVelocity/y', str(sv.get('y', 0.0)))
            db.setValue(xpath + '/surfaceVelocity/z', str(sv.get('z', 0.0)))
