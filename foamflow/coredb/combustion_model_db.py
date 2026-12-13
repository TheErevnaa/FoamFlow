#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
from foamflow.coredb import coredb


class CombustionModel(Enum):
    OFF = 'off'
    LAMINAR = 'laminar'
    PASR = 'pasr'
    EDC = 'edc'
    DIFFUSION = 'diffusion'
    INFINITELY_FAST_CHEMISTRY = 'infinitelyFastChemistry'
    FSD = 'fsd'
    ZONE_COMBUSTION = 'zoneCombustion'
    PREMIXED = 'premixed'


# The three enums below mirror OpenFOAM Foundation v13 runtime-selection
# tables. They previously held v8 names (XiModel algebraic/fixed) and a
# correlation v13 never had (GuldersEGR); the premixed page now writes these
# names straight into constant/combustionProperties, so a wrong member here
# becomes a solver abort.
class XiModel(Enum):
    EQUILIBRIUM = 'equilibrium'
    TRANSPORT = 'transport'
    UNIFORM_CONSTANT = 'uniformConstant'


class SuModel(Enum):
    UNSTRAINED = 'unstrained'
    LINEAR_EQUILIBRIUM = 'linearEquilibrium'
    TRANSPORT = 'transport'
    UNIFORM_CONSTANT = 'uniformConstant'


class XiEqModel(Enum):
    CONSTANT = 'constant'
    GULDER = 'Gulder'
    # A wrapper: instability.C reads XiEqIn/lambdaIn and then calls
    # XiEqModel::New on its OWN dict, which resolves through
    # subDict("equilibrium"). So it needs a nested equilibrium block naming one
    # of the two above -- CombustionPropertiesXi emits that shape.
    INSTABILITY = 'instability'


class FlameSpeedCorrelation(Enum):
    GULDER = 'Gulder'
    RAVI_PETERSEN = 'RaviPetersen'
    CONSTANT = 'constant'


class CombustionModelDB:
    XPATH = '/models/combustionModels'
    NON_PREMIXED_MODELS = {
        CombustionModel.LAMINAR,
        CombustionModel.PASR,
        CombustionModel.EDC,
        CombustionModel.DIFFUSION,
        CombustionModel.INFINITELY_FAST_CHEMISTRY,
        CombustionModel.FSD,
        CombustionModel.ZONE_COMBUSTION,
    }

    @classmethod
    def getCombustionModel(cls) -> CombustionModel:
        try:
            val = coredb.CoreDB().getValue(cls.XPATH + '/model')
            if not val:
                return CombustionModel.OFF
            return CombustionModel(val)
        except Exception:
            return CombustionModel.OFF

    @classmethod
    def isCombustionModelOn(cls) -> bool:
        return cls.getCombustionModel() != CombustionModel.OFF

    @classmethod
    def isPremixed(cls) -> bool:
        return cls.getCombustionModel() == CombustionModel.PREMIXED

    @classmethod
    def isNonPremixedReacting(cls) -> bool:
        return cls.getCombustionModel() in cls.NON_PREMIXED_MODELS

    @classmethod
    def modelDisplayName(cls, model: CombustionModel | None = None) -> str:
        names = {
            CombustionModel.OFF: 'Off',
            CombustionModel.LAMINAR: 'Laminar',
            CombustionModel.PASR: 'PaSR',
            CombustionModel.EDC: 'EDC',
            CombustionModel.DIFFUSION: 'Diffusion',
            CombustionModel.INFINITELY_FAST_CHEMISTRY: 'Infinitely Fast Chemistry',
            CombustionModel.FSD: 'FSD',
            CombustionModel.ZONE_COMBUSTION: 'Zone Combustion',
            CombustionModel.PREMIXED: 'Premixed (XiFluid)',
        }
        return names.get(model or cls.getCombustionModel(), 'Off')
