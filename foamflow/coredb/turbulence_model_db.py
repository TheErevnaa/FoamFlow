#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, auto

from PySide6.QtCore import QCoreApplication

from foamflow.coredb import coredb
from .models_db import IndexedEnum


class TurbulenceModel(IndexedEnum):
    INVISCID            = 'inviscid'
    LAMINAR             = 'laminar'
    SPALART_ALLMARAS    = 'spalartAllmaras'
    K_EPSILON           = 'k-epsilon'
    TRANSITION_SST      = 'transitionSST'
    K_OMEGA             = 'k-omega'
    DES                 = 'des'
    LES                 = 'les'


TurbulenceRasModels = {
    TurbulenceModel.SPALART_ALLMARAS,
    TurbulenceModel.K_EPSILON,
    TurbulenceModel.K_OMEGA,
    TurbulenceModel.TRANSITION_SST
}


class KEpsilonModel(IndexedEnum):
    STANDARD = 'standard'
    RNG = 'rng'
    REALIZABLE = 'realizable'


class NearWallTreatment(IndexedEnum):
    STANDARD_WALL_FUNCTIONS = 'standardWallFunctions'
    ENHANCED_WALL_TREATMENT = 'enhancedWallTreatment'


class KOmegaModel(Enum):
    SST = 'SST'


class RANSModel(Enum):
    SPALART_ALLMARAS = 'spalartAllmaras'
    K_OMEGA_SST = 'kOmegaSST'


class ShieldingFunctions(Enum):
    DDES = 'DDES'
    IDDES = 'IDDES'


class SubgridScaleModel(Enum):
    SMAGORINSKY = 'Smagorinsky'
    WALE = 'WALE'
    DYNAMIC_KEQN = 'dynamicKEqn'
    KEQN = 'kEqn'


class LengthScaleModel(Enum):
    CUBE_ROOT_VOLUME = 'cubeRootVol'
    VAN_DRIEST = 'vanDriest'
    SMOOTH = 'smooth'
    MAX_DELTA_XYZ = 'maxDeltaxyz'
    IDDES_DELTA = 'IDDESDelta'
    PRANDTL = 'Prandtl'


class SubgridKineticEnergySpecificationMethod(Enum):
    SUBGRID_SCALE_K = 'subgridScaleK'
    SUBGRID_SCALE_INTENSITY = 'subgridScaleIntensity'
    # Recycling / developed LES inlet: k mapped from the internal field.
    MAPPED_INTERNAL_VALUE = 'mappedInternalValue'


class TurbulenceFields(Enum):
    K = auto()
    EPSILON = auto()
    OMEGA = auto()
    NU_TILDA = auto()


class TurbulenceModelsDB:
    TURBULENCE_MODELS_XPATH = '/models/turbulenceModels'

    _RANSToRASModelMap = {
        RANSModel.SPALART_ALLMARAS: TurbulenceModel.SPALART_ALLMARAS,
        RANSModel.K_OMEGA_SST:      TurbulenceModel.K_OMEGA
    }

    # Registry keys the legacy /model + sub-path derivation can already produce.
    # For these, /modelKey is NOT trusted (legacy derivation wins) so direct-set
    # callers and pre-modelKey projects keep their exact behaviour.
    _LEGACY_TAXONOMY_KEYS = frozenset({
        'laminar', 'SpalartAllmaras', 'kEpsilon', 'RNGkEpsilon', 'realizableKE',
        'kOmegaSST', 'kOmegaSSTLM',
        'SpalartAllmarasDES', 'SpalartAllmarasDDES', 'SpalartAllmarasIDDES',
        'kOmegaSSTDES', 'Smagorinsky', 'WALE', 'kEqn', 'dynamicKEqn',
    })

    @classmethod
    def getModel(cls, db=None):
        db = db or coredb.CoreDB()
        return TurbulenceModel(db.getValue(cls.TURBULENCE_MODELS_XPATH + '/model'))

    @classmethod
    def getDESRansModel(cls, db=None):
        db = db or coredb.CoreDB()
        return (RANSModel(db.getValue(cls.TURBULENCE_MODELS_XPATH + '/des/RANSModel'))
                if cls.getModel(db) == TurbulenceModel.DES else None)

    @classmethod
    def getLESSubgridScaleModel(cls, db=None):
        db = db or coredb.CoreDB()
        return (SubgridScaleModel(db.getValue(cls.TURBULENCE_MODELS_XPATH + '/les/subgridScaleModel'))
                if cls.getModel(db) == TurbulenceModel.LES else None)

    @classmethod
    def isLESKEqnModel(cls, db=None):
        return TurbulenceModelsDB.getLESSubgridScaleModel(db) in (SubgridScaleModel.DYNAMIC_KEQN, SubgridScaleModel.KEQN)

    @classmethod
    def isLESSpalartAllmarasModel(cls, db=None):
        return TurbulenceModelsDB.getLESSubgridScaleModel(db) in (SubgridScaleModel.SMAGORINSKY, SubgridScaleModel.WALE)

    @classmethod
    def getRASModel(cls, db=None):
        db = db or coredb.CoreDB()
        turbulenceModel = cls.getModel(db)
        if turbulenceModel in TurbulenceRasModels:
            return turbulenceModel

        ransModel = TurbulenceModelsDB.getDESRansModel(db)
        return cls._RANSToRASModelMap[ransModel] if ransModel in cls._RANSToRASModelMap else None

    @classmethod
    def updateModel(cls, db, model):
        if TurbulenceModelsDB.getModel() == model:
            return

        db.setValue(TurbulenceModelsDB.TURBULENCE_MODELS_XPATH + '/model', model.value)

    @classmethod
    def getSimulationType(cls, db=None):
        db = db or coredb.CoreDB()
        model = cls.getModel(db)
        if model in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
            return 'laminar'

        # v13: derive from the registry entry for the authoritative modelKey
        # (RAS / LES / laminar). DES models carry simulation_type 'LES' in the
        # registry, matching how the writer emits them. getModelKey() applies the
        # legacy-vs-canonical resolution, so this stays consistent with it.
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13:
            from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
            entry = TurbulenceRegistry.instance().get_model(cls.getModelKey(db))
            if entry and entry.simulation_type:
                return entry.simulation_type

        if db.exists(cls.TURBULENCE_MODELS_XPATH + '/simulationType'):
            val = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/simulationType')
            if val:
                return val
        
        if model in (TurbulenceModel.SPALART_ALLMARAS, TurbulenceModel.K_EPSILON, TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST):
            return 'RAS'
        elif model == TurbulenceModel.DES:
            return 'DES'
        elif model == TurbulenceModel.LES:
            return 'LES'
        return 'laminar'

    @classmethod
    def getModelKey(cls, db=None):
        db = db or coredb.CoreDB()

        # v13: /modelKey carries the precise selection. We trust it ONLY for
        # models the legacy 8-enum taxonomy cannot express (LRR, SSG,
        # kOmegaSSTSAS, v2f, kOmega, Launder-Sharma / buoyant / Lahey / mixture
        # k-epsilon). For legacy-taxonomy keys we keep deriving from /model +
        # sub-paths, so direct-set callers (and old projects that set /model
        # without /modelKey) behave exactly as before. A coarse-family match
        # between /modelKey and /model guards against a stale /modelKey.
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() == OpenFoamBackend.OPENFOAM_V13 and \
                db.exists(cls.TURBULENCE_MODELS_XPATH + '/modelKey'):
            mkey = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/modelKey')
            if mkey and mkey not in cls._LEGACY_TAXONOMY_KEYS:
                from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
                entry = TurbulenceRegistry.instance().get_model(mkey)
                if entry is not None:
                    coarse = cls._FAMILY_TO_COARSE.get(entry.family)
                    model_val = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/model')
                    if coarse is not None and (not model_val or model_val == coarse.value):
                        return mkey

        model_val = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/model')
        if not model_val:
            return 'laminar'

        model = TurbulenceModel(model_val)
        if model in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
            return 'laminar'
        elif model == TurbulenceModel.SPALART_ALLMARAS:
            return 'SpalartAllmaras'
        elif model == TurbulenceModel.K_EPSILON:
            # Check if modelKey is a custom (non-standard) k-epsilon key
            if db.exists(cls.TURBULENCE_MODELS_XPATH + '/modelKey'):
                mkey = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/modelKey')
                standard_k_epsilon_keys = ('kEpsilon', 'RNGkEpsilon', 'realizableKE')
                other_categories_keys = (
                    'laminar', 'SpalartAllmaras', 'kOmegaSST', 'kOmegaSSTLM',
                    'SpalartAllmarasDES', 'SpalartAllmarasDDES', 'SpalartAllmarasIDDES', 'kOmegaSSTDES',
                    'Smagorinsky', 'WALE', 'kEqn', 'dynamicKEqn'
                )
                if mkey and mkey not in standard_k_epsilon_keys and mkey not in other_categories_keys:
                    return mkey

            sub = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/k-epsilon/model')
            if sub == 'standard':
                return 'kEpsilon'
            elif sub == 'rng':
                return 'RNGkEpsilon'
            elif sub == 'realizable':
                return 'realizableKE'
            return 'kEpsilon'
        elif model == TurbulenceModel.K_OMEGA:
            return 'kOmegaSST'
        elif model == TurbulenceModel.TRANSITION_SST:
            # Two transition models share the coarse TRANSITION_SST bucket; the
            # precise one lives in /modelKey (registry-driven).
            if db.exists(cls.TURBULENCE_MODELS_XPATH + '/modelKey'):
                mkey = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/modelKey')
                if mkey == 'kkLOmega':
                    return 'kkLOmega'
            return 'kOmegaSSTLM'
        elif model == TurbulenceModel.DES:
            rans = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/des/RANSModel')
            delayed = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/des/DESOptions/delayedDES') == 'true'
            sf = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/des/shieldingFunctions')
            if rans == 'spalartAllmaras':
                if delayed:
                    if sf == 'IDDES':
                        return 'SpalartAllmarasIDDES'
                    elif sf == 'DDES':
                        return 'SpalartAllmarasDDES'
                return 'SpalartAllmarasDES'
            elif rans == 'kOmegaSST':
                return 'kOmegaSSTDES'
            return 'SpalartAllmarasDES'
        elif model == TurbulenceModel.LES:
            sgs = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/les/subgridScaleModel')
            if sgs == 'Smagorinsky':
                return 'Smagorinsky'
            elif sgs == 'WALE':
                return 'WALE'
            elif sgs == 'kEqn':
                return 'kEqn'
            elif sgs == 'dynamicKEqn':
                return 'dynamicKEqn'
            return 'Smagorinsky'
        return 'laminar'

    # Registry family -> coarse /model enum. The coarse enum is a field/BC
    # bucket consumed by getModel() sites (BC writers, material dialogs); the
    # precise selection lives in /modelKey. New families bucket onto the coarse
    # enum that produces the right base 0/ fields (e.g. reynolds-stress and v2f
    # need k+epsilon+nut, so they bucket as K_EPSILON; their extra fields R/v2/f
    # come from the registry required_fields, not the coarse enum).
    _FAMILY_TO_COARSE = {
        'laminar':          TurbulenceModel.LAMINAR,
        'spalart-allmaras': TurbulenceModel.SPALART_ALLMARAS,
        'k-epsilon':        TurbulenceModel.K_EPSILON,
        'multiphase-rans':  TurbulenceModel.K_EPSILON,
        'reynolds-stress':  TurbulenceModel.K_EPSILON,
        'v2f':              TurbulenceModel.K_EPSILON,
        'k-omega':          TurbulenceModel.K_OMEGA,
        'transition':       TurbulenceModel.TRANSITION_SST,
        'subgrid-scale':    TurbulenceModel.LES,
        'DES':              TurbulenceModel.DES,
    }

    @classmethod
    def setModelKey(cls, db, model_key):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/modelKey', model_key)

        # Legacy sub-path side-effects for keys the old taxonomy understands,
        # so the (still-present) legacy derivation and sub-path consumers stay
        # consistent.
        mapping = {
            'laminar': (TurbulenceModel.LAMINAR, None),
            'SpalartAllmaras': (TurbulenceModel.SPALART_ALLMARAS, None),
            'kEpsilon': (TurbulenceModel.K_EPSILON, 'standard'),
            'RNGkEpsilon': (TurbulenceModel.K_EPSILON, 'rng'),
            'realizableKE': (TurbulenceModel.K_EPSILON, 'realizable'),
            'kOmegaSST': (TurbulenceModel.K_OMEGA, 'SST'),
            'kOmegaSSTLM': (TurbulenceModel.TRANSITION_SST, None),
            'kkLOmega': (TurbulenceModel.TRANSITION_SST, None),
            'SpalartAllmarasDES': (TurbulenceModel.DES, 'spalartAllmaras'),
            'SpalartAllmarasDDES': (TurbulenceModel.DES, 'spalartAllmaras'),
            'SpalartAllmarasIDDES': (TurbulenceModel.DES, 'spalartAllmaras'),
            'kOmegaSSTDES': (TurbulenceModel.DES, 'kOmegaSST'),
            'Smagorinsky': (TurbulenceModel.LES, 'Smagorinsky'),
            'WALE': (TurbulenceModel.LES, 'WALE'),
            'kEqn': (TurbulenceModel.LES, 'kEqn'),
            'dynamicKEqn': (TurbulenceModel.LES, 'dynamicKEqn'),
        }
        if model_key in mapping:
            model, sub = mapping[model_key]
            db.setValue(cls.TURBULENCE_MODELS_XPATH + '/model', model.value)
            if model == TurbulenceModel.K_EPSILON:
                db.setValue(cls.TURBULENCE_MODELS_XPATH + '/k-epsilon/model', sub)
            elif model == TurbulenceModel.K_OMEGA:
                db.setValue(cls.TURBULENCE_MODELS_XPATH + '/k-omega/model', sub)
            elif model == TurbulenceModel.DES:
                db.setValue(cls.TURBULENCE_MODELS_XPATH + '/des/RANSModel', sub)
                if model_key == 'SpalartAllmarasDDES':
                    db.setValue(cls.TURBULENCE_MODELS_XPATH + '/des/DESOptions/delayedDES', 'true')
                    db.setValue(cls.TURBULENCE_MODELS_XPATH + '/des/shieldingFunctions', 'DDES')
                elif model_key == 'SpalartAllmarasIDDES':
                    db.setValue(cls.TURBULENCE_MODELS_XPATH + '/des/DESOptions/delayedDES', 'true')
                    db.setValue(cls.TURBULENCE_MODELS_XPATH + '/des/shieldingFunctions', 'IDDES')
                elif model_key == 'SpalartAllmarasDES':
                    db.setValue(cls.TURBULENCE_MODELS_XPATH + '/des/DESOptions/delayedDES', 'false')
            elif model == TurbulenceModel.LES:
                db.setValue(cls.TURBULENCE_MODELS_XPATH + '/les/subgridScaleModel', sub)
            return

        # Keys outside the legacy taxonomy (LRR, SSG, kOmegaSSTSAS, v2f, kOmega,
        # LaunderSharmaKE, buoyant/Lahey/mixture k-epsilon): derive the coarse
        # /model bucket from the registry family. /modelKey carries the precise
        # selection that the writer + field resolver consume.
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        entry = TurbulenceRegistry.instance().get_model(model_key)
        coarse = cls._FAMILY_TO_COARSE.get(
            entry.family if entry else '', TurbulenceModel.K_EPSILON)
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/model', coarse.value)

    @classmethod
    def getTurbulence(cls, db=None):
        db = db or coredb.CoreDB()
        val = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/turbulence')
        return val == 'true'

    @classmethod
    def setTurbulence(cls, db, value):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/turbulence', 'true' if value else 'false')

    @classmethod
    def setSimulationType(cls, db, value):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/simulationType', value)

    @classmethod
    def getPrintCoeffs(cls, db=None):
        db = db or coredb.CoreDB()
        val = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/printCoeffs')
        return val == 'true'

    @classmethod
    def setPrintCoeffs(cls, db, value):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/printCoeffs', 'true' if value else 'false')

    @classmethod
    def getCoeffValue(cls, model_key, name, db=None):
        db = db or coredb.CoreDB()
        is_les = model_key in ('Smagorinsky', 'WALE', 'kEqn', 'dynamicKEqn', 'DeardorffDiffStress', 'dynamicLagrangian') or model_key.endswith('DES')
        parent_xpath = cls.TURBULENCE_MODELS_XPATH + ('/LES' if is_les else '/RAS')
        xpath = f"{parent_xpath}/coefficients/{model_key}Coeffs/{name}"
        if db.exists(xpath):
            return db.getValue(xpath)
        return None

    @classmethod
    def setCoeffValue(cls, db, model_key, name, value):
        is_les = model_key in ('Smagorinsky', 'WALE', 'kEqn', 'dynamicKEqn', 'DeardorffDiffStress', 'dynamicLagrangian') or model_key.endswith('DES')
        parent_xpath = cls.TURBULENCE_MODELS_XPATH + ('/LES' if is_les else '/RAS')
        
        coeffs_xpath = parent_xpath + '/coefficients'
        model_coeffs_xpath = f"{coeffs_xpath}/{model_key}Coeffs"
        if not db.exists(model_coeffs_xpath):
            db.addElementFromString(coeffs_xpath, f'<{model_key}Coeffs xmlns="https://foamflow.org"/>')
            
        coeff_xpath = f"{model_coeffs_xpath}/{name}"
        if not db.exists(coeff_xpath):
            db.addElementFromString(model_coeffs_xpath, f'<{name} xmlns="https://foamflow.org">{value}</{name}>')
        else:
            db.setValue(coeff_xpath, value)

    # ---- MOD-009 / MA-019: optional leaves, written only when set ----

    _VANDRIEST_LEAVES = ('yPlusCutOff', 'minWallFaceFraction')

    @classmethod
    def _optionalXPath(cls, name):
        if name == 'kMin':
            return cls.TURBULENCE_MODELS_XPATH + '/kMin'
        return cls.TURBULENCE_MODELS_XPATH + '/LES/vanDriest/' + name

    @classmethod
    def getOptionalSetting(cls, name, db=None):
        """kMin / yPlusCutOff / minWallFaceFraction as text, or None when unset."""
        db = db or coredb.CoreDB()
        xp = cls._optionalXPath(name)
        if db.exists(xp):
            val = db.getValue(xp)
            if val is not None and str(val).strip():
                return str(val).strip()
        return None

    @classmethod
    def setOptionalSetting(cls, db, name, value):
        value = (value or '').strip()
        xp = cls._optionalXPath(name)
        if not value:
            if db.exists(xp):
                db.removeElement(xp)
            return
        if db.exists(xp):
            db.setValue(xp, value)
            return
        parent = xp.rsplit('/', 1)[0]
        if name in cls._VANDRIEST_LEAVES and not db.exists(parent):
            db.addElementFromString(parent.rsplit('/', 1)[0],
                                    '<vanDriest xmlns="https://foamflow.org"/>')
        db.addElementFromString(parent, f'<{name} xmlns="https://foamflow.org">{value}</{name}>')

    @classmethod
    def getDeltaModel(cls, db=None):
        db = db or coredb.CoreDB()
        delta_val = db.getValue(cls.TURBULENCE_MODELS_XPATH + '/LES/delta')
        if delta_val and delta_val != 'cubeRootVol':
            return delta_val
        if db.exists(cls.TURBULENCE_MODELS_XPATH + '/les/lengthScaleModel'):
            return db.getValue(cls.TURBULENCE_MODELS_XPATH + '/les/lengthScaleModel')
        return delta_val or 'cubeRootVol'

    @classmethod
    def setDeltaModel(cls, db, value):
        # Both schema blocks and LengthScaleModel carry the same six-value
        # vocabulary. Keep the legacy/shared leaf in step with the v13 leaf so
        # a document written here is constructible by either reader.
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/les/lengthScaleModel', value)
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/LES/delta', value)

    @classmethod
    def getRawMomentumTransport(cls, db=None):
        db = db or coredb.CoreDB()
        xpath = cls.TURBULENCE_MODELS_XPATH + '/expert/rawMomentumTransport'
        if db.exists(xpath):
            return db.getValue(xpath)
        return None

    @classmethod
    def setRawMomentumTransport(cls, db, value):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/expert/rawMomentumTransport', value)

    @classmethod
    def getRawModelCoeffs(cls, db=None):
        db = db or coredb.CoreDB()
        xpath = cls.TURBULENCE_MODELS_XPATH + '/expert/rawModelCoeffs'
        if db.exists(xpath):
            return db.getValue(xpath)
        return None

    @classmethod
    def setRawModelCoeffs(cls, db, value):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/expert/rawModelCoeffs', value)

    @classmethod
    def getEnergyPrandtlNumber(cls, db=None):
        db = db or coredb.CoreDB()
        return db.getValue(cls.TURBULENCE_MODELS_XPATH + '/thermal/energyPrandtlNumber')

    @classmethod
    def setEnergyPrandtlNumber(cls, db, value, label=None):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/thermal/energyPrandtlNumber', value, label)

    @classmethod
    def getWallPrandtlNumber(cls, db=None):
        db = db or coredb.CoreDB()
        return db.getValue(cls.TURBULENCE_MODELS_XPATH + '/thermal/wallPrandtlNumber')

    @classmethod
    def setWallPrandtlNumber(cls, db, value, label=None):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/thermal/wallPrandtlNumber', value, label)

    @classmethod
    def getTurbulentSchmidtNumber(cls, db=None):
        db = db or coredb.CoreDB()
        return db.getValue(cls.TURBULENCE_MODELS_XPATH + '/speciesAndScalars/turbulentSchmidtNumber')

    @classmethod
    def setTurbulentSchmidtNumber(cls, db, value, label=None):
        db.setValue(cls.TURBULENCE_MODELS_XPATH + '/speciesAndScalars/turbulentSchmidtNumber', value, label)



class TurbulenceField:
    def __init__(self, field, symbol, unit, sourceUnits, xpathName):
        self._field = field
        self._symbol = symbol
        self._unit = unit
        self._sourceUnits = sourceUnits
        self._xpathName = xpathName

    @property
    def xpathName(self):
        return self._xpathName

    @property
    def symbol(self):
        return self._symbol

    @property
    def unit(self):
        return self._unit

    @property
    def sourceUnits(self):
        return self._sourceUnits

    def name(self):
        return {
            TurbulenceFields.K:         QCoreApplication.translate('TurbulenceModel', 'Turbulent Kinetic Energy'),
            TurbulenceFields.EPSILON:   QCoreApplication.translate('TurbulenceModel', 'Turbulent Dissipation Rate'),
            TurbulenceFields.OMEGA:     QCoreApplication.translate('TurbulenceModel', 'Specific Dissipation Rate'),
            TurbulenceFields.NU_TILDA:  QCoreApplication.translate('TurbulenceModel', 'Modified Turbulent Viscosity'),
        }.get(self._field)

    def getLabelText(self):
        return f'{self._symbol} ({self._unit})'
