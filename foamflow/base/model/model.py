#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum, auto

from PySide6.QtCore import QCoreApplication

from foamflow.coredb.libdb import ElementEnum
from foamflow.coredb import coredb


MODELS_XPATH = '/models'
ENERGY_MODELS_XPATH     = '/models/energyModels'


class Models(Enum):
    TURBULENCE  = auto()
    ENERGY      = auto()
    FLOW_TYPE   = auto()
    MULTIPHASE  = auto()
    SOLVER_TYPE = auto()
    SPECIES     = auto()
    SCALARS     = auto()
    DPM         = auto()
    RADIATION   = auto()
    COMBUSTION  = auto()
    SPECIES_COMBUSTION = auto()
    FILM        = auto()
    STRUCTURAL  = auto()
    ADVANCED_FVMODELS = auto()
    SOLIDIFICATION_MELTING = auto()



class DPMParticleType(ElementEnum):
    NONE        = 'none'
    INERT       = 'inert'
    DROPLET     = 'droplet'
    COMBUSTING  = 'combusting'
    DENSE       = 'dense'


class DPMTrackingScheme(ElementEnum):
    IMPLICIT    = 'implicit'
    # analytic removed (T9 R1): v13 tracks linear | parabolic (cloud.C:505); analytical stays an integration scheme


class DPMDragForce(ElementEnum):
    SPHERICAL               = 'sphereDrag'
    NON_SPHERICAL           = 'nonSphereDrag'
    DISTORTED_SPHERE        = 'distortedSphereDrag'
    WEN_AND_YU              = 'WenYuDrag'
    GIDASPOW                = 'ErgunWenYuDrag'
    DU_PIESSIS_AND_MASLIYAH = 'PlessisMasliyahDrag'
    # TomiyamaDrag withdrawn (T8-S10): no v13 parcel force, makeParcelForces.H:54-67


class DPMLiftForce(ElementEnum):
    NONE        = 'none'
    SAFFMAN_MEI = 'SaffmanMeiLiftForce'
    TOMIYAMA    = 'TomiyamaLift'


class Contamination(ElementEnum):
    NO_CONTAMINATION        = 'pure'
    SLIGHT_CONTAMINATION    = 'slight'
    FULL_CONTAMINATION      = 'full'


class DPMTurbulentDispersion(ElementEnum):
    NONE                    = 'none'
    STOCHASTIC_DISPERSION  = 'stochasticDispersionRAS'
    GRADIENT_DISPERSION     = 'gradientDispersionRAS'


class DPMHeatTransferSpeicification(ElementEnum):
    NONE            = 'none'
    RANZ_MARHALL    = 'RanzMarshall'


class DPMEvaporationModel(ElementEnum):
    NONE                            = 'none'
    DIFFUSION_CONTROLLED            = 'diffusionControlled'
    CONVECTION_DIFFUSION_CONTROLLED = 'convectionDiffusionControlled'


class DPMEnthalpyTransferType(ElementEnum):
    ENTHALPY_DIFFENENCE = 'enthalpyDifference'
    LATENT_HEAT         = 'latentHeat'


class DPMDevolatilisationModel(ElementEnum):
    NONE = 'none'
    CONSTANT_RATE = 'constantRate'
    # singleRate withdrawn (T8-S10 RX2-008): makeReactingMultiphaseParcelDevolatilisationModels.H:40-44


class DPMSurfaceReactionModel(ElementEnum):
    NONE = 'none'
    CO_XIDATION_DIFFUSION_LIMITED_RATE = 'COxidationDiffusionLimitedRate'
    CO_XIDATION_KINETIC_DIFFUSION_LIMITED_RATE = 'COxidationKineticDiffusionLimitedRate'
    CO_XIDATION_INTRINSIC_RATE = 'COxidationIntrinsicRate'


class DPMInjectionType(ElementEnum):
    POINT               = 'point'
    SURFACE             = 'surface'
    CONE                = 'cone'
    # simpleCone removed (T9 R1): v13 has no simpleCone; Cone writes the same coneInjection
    PATCH_FLOW_RATE     = 'patchFlowRate'       # patchFlowRateInjection
    CELL_ZONE           = 'cellZone'            # cellZoneInjection
    FIELD_ACTIVATED     = 'fieldActivated'      # fieldActivatedInjection (lower priority)
    LOOKUP_TABLE        = 'lookupTable'         # kinematicLookupTableInjection (lower priority)


class DPMDiameterDistribution(ElementEnum):
    UNIFORM             = 'uniform'             # v13 uniform: min to max (uniform.C:75-76)
    # 'linear' removed (item 30, 2026-12-08): it was FoamFlow's old name for v13 uniform
    ROSIN_RAMMLER       = 'rosinRammler'
    MASS_ROSIN_RAMMLER  = 'massRosinRammler'
    NORMAL              = 'normal'
    FIXED_VALUE         = 'fixedValue'          # v13 fixedValue: one diameter (fixedValue.C:57)
    EXPONENTIAL         = 'exponential'         # exponential distribution
    GENERAL             = 'general'             # user-supplied tabulated PDF
    # MA-064: src/OpenFOAM/distributions/{multiFixedValue,multiNormal,tabulatedCumulative}
    MULTI_FIXED_VALUE   = 'multiFixedValue'     # generalTable rows: value strength
    MULTI_NORMAL        = 'multiNormal'         # generalTable rows: mu sigma strength
    TABULATED_CUMULATIVE = 'tabulatedCumulative'  # generalTable rows: size cumulativeProbability


class DPMFlowRateSpec(ElementEnum):
    PARTICLE_COUNT  = 'particleCount'
    PARTICLE_VOLUME = 'particleVolume'


class DPMConeInjectorType(ElementEnum):
    POINT   = 'point'
    DISC    = 'disc'


class DPMParticleSpeed(ElementEnum):
    FROM_INJECTION_SPEED    = 'fromInjectionSpeed'
    FROM_PRESSURE           = 'fromPressure'
    FROM_DISCHARGE_COEFF    = 'fromDischargeCoeff'


class DPMParticleVelocityType(ElementEnum):
    CONSTANT    = 'constant'
    FACE_VALUE  = 'faceValue'
    CELL_VALUE  = 'cellValue'


# ── Patch interaction model selector (global model, not per-patch) ────────────
class DPMPatchInteractionModel(ElementEnum):
    LOCAL_INTERACTION        = 'localInteraction'       # default: per-patch escape/stick/rebound
    STANDARD_WALL_INTERACTION = 'standardWallInteraction'  # global escape/stick/rebound
    REBOUND                  = 'rebound'                # global perfect reflect


DPM_INJECTION_TYPE_TEXTS = {
    DPMInjectionType.POINT          : QCoreApplication.translate('DPM', 'Point'),
    DPMInjectionType.SURFACE        : QCoreApplication.translate('DPM', 'Surface'),
    DPMInjectionType.CONE           : QCoreApplication.translate('DPM', 'Cone Nozzle'),

    DPMInjectionType.PATCH_FLOW_RATE: QCoreApplication.translate('DPM', 'Patch Flow Rate'),
    DPMInjectionType.CELL_ZONE      : QCoreApplication.translate('DPM', 'Cell Zone'),
    DPMInjectionType.FIELD_ACTIVATED: QCoreApplication.translate('DPM', 'Field Activated'),
    DPMInjectionType.LOOKUP_TABLE   : QCoreApplication.translate('DPM', 'Lookup Table'),
}


class ModelManager:
    @staticmethod
    def energyModelOn(db=None):
        if db is None:
            import warnings
            warnings.warn("energyModelOn without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(ENERGY_MODELS_XPATH, 'on')

    @staticmethod
    def energyModelOff(db=None):
        if db is None:
            import warnings
            warnings.warn("energyModelOff without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        db.setValue(ENERGY_MODELS_XPATH, 'off')
