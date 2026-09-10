#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass, field
from lxml import etree

from foamflow.base.base import BatchableNumber, Function1Scalar, Function1Vector
from foamflow.base.boundary.boundary import PatchInteractionType
from foamflow.base.xml_helper import Vector
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.libdb import boolToXml, E, nsmap, xmlToBool
from .model import MODELS_XPATH, DPMParticleType, DPMTrackingScheme, DPMDragForce, DPMLiftForce, Contamination
from .model import DPMTurbulentDispersion, DPMHeatTransferSpeicification, DPMEvaporationModel, DPMEnthalpyTransferType
from .model import DPMInjectionType, DPMDiameterDistribution, DPMFlowRateSpec, DPMParticleSpeed, DPMParticleVelocityType
from .model import DPMConeInjectorType, DPMDevolatilisationModel, DPMSurfaceReactionModel

DPM_MODELS_XPATH = f'{MODELS_XPATH}/DPMModels'


def _denseCollisionActive(cloud) -> bool:
    """True only when a cloud really carries dense particle-particle coupling.

    The DPM dialog seeds collision/packing DEFAULTS on every cloud, so testing
    for the mere PRESENCE of a 'collisionModel' key classified an ordinary
    kinematic cloud as dense — which routed a plain fluid case to
    incompressibleDenseParticleFluid (and, with collisionModel 'none', to the
    non-existent family 'dpm_dense_none'). Test the VALUES instead.
    """
    def _active(source, key):
        value = (source or {}).get(key)
        return bool(value) and str(value).strip().lower() not in ('none', 'off', 'false')

    for source in (getattr(cloud, 'physical_properties', None),
                   getattr(cloud, 'lagrangian_models', None)):
        for key in ('collisionModel', 'packingModel'):
            if _active(source, key):
                return True
        # MPPIC clouds declare their averaging/correction models instead.
        for key in ('averagingModel', 'correctionLimitingMethod', 'damping', 'isotropy'):
            if _active(source, key):
                return True
    return False



def _batchOr(e, tag: str, default: str) -> BatchableNumber:
    """BatchableNumber for e/<tag>, or BatchableNumber(default) when absent — so
    an injection authored with only the fields that matter still round-trips."""
    child = e.find(tag, namespaces=nsmap)
    return BatchableNumber.fromElement(child) if child is not None else BatchableNumber(default)

# Keep original dataclasses for imports and backward compatibility
@dataclass
class InertProperties:
    inertParticle: str

    @staticmethod
    def fromElement(e):
        return InertProperties(inertParticle=e.find('inertParticle', namespaces=nsmap).text)

    def toElement(self, tag: str):
        return E(tag, E('inertParticle', self.inertParticle))

@dataclass
class DropletCompositionMaterial:
    mid: str
    composition: str

    @staticmethod
    def fromElement(e):
        return DropletCompositionMaterial(mid=e.find('mid', namespaces=nsmap).text,
                                          composition=e.find('composition', namespaces=nsmap).text)

    def toXML(self):
        return f'<mid>{self.mid}</mid><composition>{self.composition}</composition>'

    def toElement(self, tag: str):
        return E(tag, E('mid', self.mid), E('composition', self.composition))

@dataclass
class DropletProperties:
    composition: list[DropletCompositionMaterial]
    temperature: BatchableNumber

    @staticmethod
    def fromElement(e):
        composition = []
        for material in e.findall('composition/material', namespaces=nsmap):
            composition.append(DropletCompositionMaterial.fromElement(material))
        return DropletProperties(composition=composition,
                                 temperature=BatchableNumber.fromElement(e.find('temperature', namespaces=nsmap)))

    def toElement(self, tag: str):
        compositionElement =  E('composition')
        compositionElement.extend([c.toElement('material') for c in self.composition])
        return E(tag, compositionElement, self.temperature.toElement('temperature'))

@dataclass
class NumericalConditions:
    interactionWithContinuousPhase: bool
    maxParticleCourantNumber: BatchableNumber
    DPMIterationInterval: BatchableNumber
    nodeBasedAveraging: bool
    trackingScheme: DPMTrackingScheme

    @staticmethod
    def fromElement(e):
        return NumericalConditions(
            interactionWithContinuousPhase=xmlToBool(e.find('interactionWithContinuousPhase', namespaces=nsmap).text),
            maxParticleCourantNumber=BatchableNumber.fromElement(e.find('maxParticleCourantNumber', namespaces=nsmap)),
            DPMIterationInterval=BatchableNumber.fromElement(e.find('DPMIterationInterval', namespaces=nsmap)),
            nodeBasedAveraging=xmlToBool(e.find('nodeBasedAveraging', namespaces=nsmap).text),
            trackingScheme=DPMTrackingScheme(e.find('trackingScheme', namespaces=nsmap).text))

    def toElement(self, tag: str):
        return E(tag,
                 E('interactionWithContinuousPhase', self.interactionWithContinuousPhase),
                 self.maxParticleCourantNumber.toElement('maxParticleCourantNumber'),
                 self.DPMIterationInterval.toElement('DPMIterationInterval'),
                 E('nodeBasedAveraging', self.nodeBasedAveraging),
                 self.trackingScheme.toElement('trackingScheme'))

@dataclass
class NonSphereDrag:
    shapeFactor: BatchableNumber

    @staticmethod
    def fromElement(e):
        return NonSphereDrag(shapeFactor=BatchableNumber.fromElement(e.find('shapeFactor', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.shapeFactor.toElement('shapeFactor'))

@dataclass
class TomiyamaDrag:
    surfaceTension: BatchableNumber
    contamination: Contamination

    @staticmethod
    def fromElement(e):
        return TomiyamaDrag(
            surfaceTension=BatchableNumber.fromElement(e.find('surfaceTension', namespaces=nsmap)),
            contamination=Contamination(e.find('contamination', namespaces=nsmap).text))

    def toElement(self, tag: str):
        return E(tag, self.surfaceTension.toElement('surfaceTension'), self.contamination.toElement('contamination'))

@dataclass
class DragForce:
    specification: DPMDragForce
    nonSphereDrag: NonSphereDrag
    tomyamaDrag: TomiyamaDrag

    @staticmethod
    def fromElement(e):
        return DragForce(
            specification=DPMDragForce(e.find('specification', namespaces=nsmap).text),
            nonSphereDrag=NonSphereDrag.fromElement(e.find('nonSphereDrag', namespaces=nsmap)),
            tomyamaDrag=TomiyamaDrag.fromElement(e.find('TomiyamaDrag', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.specification.toElement('specification'), self.nonSphereDrag.toElement('nonSphereDrag'), self.tomyamaDrag.toElement('TomiyamaDrag'))

@dataclass
class TomiyamaLift:
    surfaceTension: BatchableNumber

    @staticmethod
    def fromElement(e):
        return TomiyamaLift(surfaceTension=BatchableNumber.fromElement(e.find('surfaceTension', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.surfaceTension.toElement('surfaceTension'))

@dataclass
class LiftForce:
    specification: DPMLiftForce
    tomiyamaLift: TomiyamaLift

    @staticmethod
    def fromElement(e):
        return LiftForce(
            specification=DPMLiftForce(e.find('specification', namespaces=nsmap).text),
            tomiyamaLift=TomiyamaLift.fromElement(e.find('TomiyamaLift', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.specification.toElement('specification'), self.tomiyamaLift.toElement('TomiyamaLift'))

@dataclass
class BrownianMotionForce:
    disabled: bool
    molecularFreePathLength: BatchableNumber
    useTurbulence: bool

    @staticmethod
    def fromElement(e):
        return BrownianMotionForce(
            disabled=xmlToBool(e.get('disabled')),
            molecularFreePathLength=BatchableNumber.fromElement(e.find('molecularFreePathLength', namespaces=nsmap)),
            useTurbulence=xmlToBool(e.find('useTurbulence', namespaces=nsmap).text))

    def toElement(self, tag: str):
        return E(tag, self.molecularFreePathLength.toElement('molecularFreePathLength'), E('useTurbulence', self.useTurbulence), disabled=boolToXml(self.disabled))

@dataclass
class KinematicModel:
    dragForce: DragForce
    liftForce: LiftForce
    gravity: bool
    pressureGradient: bool
    brownianMotionForce: BrownianMotionForce

    @staticmethod
    def fromElement(e):
        return KinematicModel(
            dragForce=DragForce.fromElement(e.find('dragForce', namespaces=nsmap)),
            liftForce=LiftForce.fromElement(e.find('liftForce', namespaces=nsmap)),
            gravity=xmlToBool(e.find('gravity', namespaces=nsmap).text),
            pressureGradient=xmlToBool(e.find('pressureGradient', namespaces=nsmap).text),
            brownianMotionForce=BrownianMotionForce.fromElement(e.find('brownianMotionForce', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.dragForce.toElement('dragForce'), self.liftForce.toElement('liftForce'), E('gravity', self.gravity), E('pressureGradient', self.pressureGradient), self.brownianMotionForce.toElement('brownianMotionForce'))

@dataclass
class RanzMarshall:
    birdCorrection: bool

    @staticmethod
    def fromElement(e):
        return RanzMarshall(birdCorrection=xmlToBool(e.find('birdCorrection', namespaces=nsmap).text))

    def toElement(self, tag: str):
        return E(tag, E('birdCorrection', self.birdCorrection))

@dataclass
class HeatTransfer:
    specification: DPMHeatTransferSpeicification
    ranzMarsahll: RanzMarshall

    @staticmethod
    def fromElement(e):
        return HeatTransfer(specification=DPMHeatTransferSpeicification(e.find('specification', namespaces=nsmap).text),
                            ranzMarsahll=RanzMarshall.fromElement(e.find('ranzMarshall', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.specification.toElement('specification'), self.ranzMarsahll.toElement('ranzMarshall'))

@dataclass
class Evaporation:
    model: DPMEvaporationModel
    enthalpyTransferType: DPMEnthalpyTransferType

    @staticmethod
    def fromElement(e):
        return Evaporation(
            model=DPMEvaporationModel(e.find('model', namespaces=nsmap).text),
            enthalpyTransferType=DPMEnthalpyTransferType(e.find('enthalpyTransferType', namespaces=nsmap).text))

    def toElement(self, tag: str):
        return E(tag, self.model.toElement('model'), self.enthalpyTransferType.toElement('enthalpyTransferType'))

@dataclass
class CombustionProperties:
    devolatilisationModel: DPMDevolatilisationModel
    surfaceReactionModel: DPMSurfaceReactionModel

    @staticmethod
    def fromElement(e):
        if e is None:
            return CombustionProperties(DPMDevolatilisationModel.NONE, DPMSurfaceReactionModel.NONE)
        devol_el = e.find('devolatilisationModel', namespaces=nsmap)
        surf_el = e.find('surfaceReactionModel', namespaces=nsmap)
        devol = DPMDevolatilisationModel(devol_el.text) if devol_el is not None else DPMDevolatilisationModel.NONE
        surf = DPMSurfaceReactionModel(surf_el.text) if surf_el is not None else DPMSurfaceReactionModel.NONE
        return CombustionProperties(devolatilisationModel=devol, surfaceReactionModel=surf)

    def toElement(self, tag: str):
        return E(tag, self.devolatilisationModel.toElement('devolatilisationModel'), self.surfaceReactionModel.toElement('surfaceReactionModel'))

@dataclass
class DenseProperties:
    collisionModel: str = 'dem'
    youngModulus: BatchableNumber = field(default_factory=lambda: BatchableNumber('70e9'))
    poissonsRatio: BatchableNumber = field(default_factory=lambda: BatchableNumber('0.24'))
    restitutionCoeff: BatchableNumber = field(default_factory=lambda: BatchableNumber('0.97'))
    frictionCoeff: BatchableNumber = field(default_factory=lambda: BatchableNumber('0.1'))
    packingModel: str = 'explicit'
    dampingModel: str = 'relaxation'
    isotropyModel: str = 'stochastic'

    @staticmethod
    def fromElement(e):
        if e is None:
            return DenseProperties()
        dem_el = e.find('dem', namespaces=nsmap)
        mppic_el = e.find('mppic', namespaces=nsmap)
        col_model_el = e.find('collisionModel', namespaces=nsmap)
        col_model = col_model_el.text if col_model_el is not None else 'dem'
        return DenseProperties(
            collisionModel=col_model,
            youngModulus=BatchableNumber.fromElement(dem_el.find('youngModulus', namespaces=nsmap)) if dem_el is not None else BatchableNumber('70e9'),
            poissonsRatio=BatchableNumber.fromElement(dem_el.find('poissonsRatio', namespaces=nsmap)) if dem_el is not None else BatchableNumber('0.24'),
            restitutionCoeff=BatchableNumber.fromElement(dem_el.find('restitutionCoeff', namespaces=nsmap)) if dem_el is not None else BatchableNumber('0.97'),
            frictionCoeff=BatchableNumber.fromElement(dem_el.find('frictionCoeff', namespaces=nsmap)) if dem_el is not None else BatchableNumber('0.1'),
            packingModel=mppic_el.find('packingModel', namespaces=nsmap).text if (mppic_el is not None and mppic_el.find('packingModel', namespaces=nsmap) is not None) else 'explicit',
            dampingModel=mppic_el.find('dampingModel', namespaces=nsmap).text if (mppic_el is not None and mppic_el.find('dampingModel', namespaces=nsmap) is not None) else 'relaxation',
            isotropyModel=mppic_el.find('isotropyModel', namespaces=nsmap).text if (mppic_el is not None and mppic_el.find('isotropyModel', namespaces=nsmap) is not None) else 'stochastic',
        )

    def toElement(self, tag: str):
        return E(tag,
                 E('collisionModel', self.collisionModel),
                 E('dem',
                   self.youngModulus.toElement('youngModulus'),
                   self.poissonsRatio.toElement('poissonsRatio'),
                   self.restitutionCoeff.toElement('restitutionCoeff'),
                   self.frictionCoeff.toElement('frictionCoeff')),
                 E('mppic',
                   E('packingModel', self.packingModel),
                   E('dampingModel', self.dampingModel),
                   E('isotropyModel', self.isotropyModel)))

# Keep other legacy structures like Injection for compatibility
@dataclass
class PointInjection:
    numberOfParticlesPerPoint: BatchableNumber  = field(default_factory=lambda: BatchableNumber('100'))
    injectionTime: BatchableNumber              = field(default_factory=lambda: BatchableNumber('0'))
    particleVelocity: Vector                    = field(default_factory=Vector.xUnit)
    positions: list[Vector]                     = field(default_factory=list)
    positionsCsvFile: str                       = ''
    # Total injected mass [kg]. > 0 switches the written manualInjection to the
    # mass-based form (massTotal + uniformParcelSize volume); 0 keeps the
    # legacy fixed-nParticle form.
    massTotal: BatchableNumber                  = field(default_factory=lambda: BatchableNumber('0'))

    @staticmethod
    def fromElement(e):
        if e is None:
            return PointInjection()
        positions = []
        for p in e.findall('positions/position', namespaces=nsmap):
            positions.append(Vector.fromElement(p))
        velocity_el = e.find('particleVelocity', namespaces=nsmap)
        return PointInjection(numberOfParticlesPerPoint=_batchOr(e, 'numberOfParticlesPerPoint', '100'),
                              injectionTime=_batchOr(e, 'injectionTime', '0'),
                              particleVelocity=(Vector.fromElement(velocity_el) if velocity_el is not None else Vector.xUnit()),
                              positions=positions,
                              positionsCsvFile=(e.findtext('positionsCsvFile', default='', namespaces=nsmap) or ''),
                              massTotal=_batchOr(e, 'massTotal', '0'))

    def toElement(self, tag: str):
        positionsElement = E('positions')
        positionsElement.extend([p.toElement('position') for p in self.positions])
        return E(tag, self.numberOfParticlesPerPoint.toElement('numberOfParticlesPerPoint'), self.injectionTime.toElement('injectionTime'), self.particleVelocity.toElement('particleVelocity'), positionsElement, E('positionsCsvFile', self.positionsCsvFile or ''), self.massTotal.toElement('massTotal'))

@dataclass
class LookupTableInjection:
    """<cloud>LookupTableInjection: parcels seeded from a user-supplied
    scalarListList table (constant/<inputFile>, e.g. the filter tutorial's
    parcelInjectionProperties imported through the Attached Data Files panel)."""
    inputFile: str          = 'parcelInjectionProperties'
    soi: str                = '0'
    duration: str           = '1'
    parcelsPerSecond: str   = '100'
    randomise: bool         = True
    uniformParcelSize: str  = 'volume'

    @staticmethod
    def fromElement(e):
        if e is None:
            return LookupTableInjection()
        return LookupTableInjection(
            inputFile=e.findtext('inputFile', default='parcelInjectionProperties', namespaces=nsmap) or 'parcelInjectionProperties',
            soi=e.findtext('soi', default='0', namespaces=nsmap) or '0',
            duration=e.findtext('duration', default='1', namespaces=nsmap) or '1',
            parcelsPerSecond=e.findtext('parcelsPerSecond', default='100', namespaces=nsmap) or '100',
            randomise=(e.findtext('randomise', default='true', namespaces=nsmap) != 'false'),
            uniformParcelSize=e.findtext('uniformParcelSize', default='volume', namespaces=nsmap) or 'volume')

    def toElement(self, tag: str):
        return E(tag,
                 E('inputFile', self.inputFile or ''),
                 E('soi', self.soi or '0'),
                 E('duration', self.duration or '1'),
                 E('parcelsPerSecond', self.parcelsPerSecond or '100'),
                 E('randomise', 'true' if self.randomise else 'false'),
                 E('uniformParcelSize', self.uniformParcelSize or 'volume'))


@dataclass
class ParticleCountParameters:
    parcelPerSecond: BatchableNumber            = field(default_factory=lambda: BatchableNumber('100'))
    numberOfParticlesPerParcel: BatchableNumber = field(default_factory=lambda: BatchableNumber('100'))

    @staticmethod
    def fromElement(e):
        return ParticleCountParameters(
            parcelPerSecond=BatchableNumber.fromElement(e.find('parcelPerSecond', namespaces=nsmap)),
            numberOfParticlesPerParcel=BatchableNumber.fromElement(e.find('numberOfParticlesPerParcel', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.parcelPerSecond.toElement('parcelPerSecond'), self.numberOfParticlesPerParcel.toElement('numberOfParticlesPerParcel'))

@dataclass
class ParticleVolumeParameters:
    parcelPerSecond: BatchableNumber    = field(default_factory=lambda: BatchableNumber('100'))
    totalMass: BatchableNumber          = field(default_factory=lambda: BatchableNumber('100'))
    volumeFlowRate: Function1Scalar     = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('100')))
    massFlowRate: BatchableNumber       = field(default_factory=lambda: BatchableNumber('100'))

    @staticmethod
    def fromElement(e):
        return ParticleVolumeParameters(
            parcelPerSecond=BatchableNumber.fromElement(e.find('parcelPerSecond', namespaces=nsmap)),
            totalMass=BatchableNumber.fromElement(e.find('totalMass', namespaces=nsmap)),
            volumeFlowRate=Function1Scalar.fromElement(e.find('volumeFlowRate', namespaces=nsmap)),
            massFlowRate=BatchableNumber.fromElement(e.find('massFlowRate', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.parcelPerSecond.toElement('parcelPerSecond'), self.totalMass.toElement('totalMass'), self.volumeFlowRate.toElement('volumeFlowRate'), self.massFlowRate.toElement('massFlowRate'))

@dataclass
class FlowRate:
    specification: DPMFlowRateSpec              = DPMFlowRateSpec.PARTICLE_COUNT
    particleCount: ParticleCountParameters      = field(default_factory=ParticleCountParameters)
    particleVolume: ParticleVolumeParameters    = field(default_factory=ParticleVolumeParameters)
    startTime: BatchableNumber                  = field(default_factory=lambda: BatchableNumber('0'))
    stopTime: BatchableNumber                   = field(default_factory=lambda: BatchableNumber('1'))

    @staticmethod
    def fromElement(e):
        if e is None:
            return FlowRate()
        return FlowRate(
            specification=DPMFlowRateSpec(e.find('specification', namespaces=nsmap).text),
            particleCount=ParticleCountParameters.fromElement(e.find('particleCount', namespaces=nsmap)),
            particleVolume=ParticleVolumeParameters.fromElement(e.find('particleVolume', namespaces=nsmap)),
            startTime=BatchableNumber.fromElement(e.find('startTime', namespaces=nsmap)),
            stopTime=BatchableNumber.fromElement(e.find('stopTime', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.specification.toElement('specification'), self.particleCount.toElement('particleCount'), self.particleVolume.toElement('particleVolume'), self.startTime.toElement('startTime'), self.stopTime.toElement('stopTime'))

@dataclass
class ConeInjection:
    injectorType: DPMConeInjectorType   = DPMConeInjectorType.DISC
    position: Function1Vector           = field(default_factory=lambda: Function1Vector(constant=Vector.xUnit()))
    axis: Function1Vector               = field(default_factory=lambda: Function1Vector(constant=Vector.zUnit()))
    outerConeAngle: Function1Scalar     = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('30')))
    innerConeAngle: Function1Scalar     = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('0')))
    outerRadius: BatchableNumber        = field(default_factory=lambda: BatchableNumber('1'))
    innerRadius: BatchableNumber        = field(default_factory=lambda: BatchableNumber('0'))
    swirlVelocity: Function1Scalar      = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('0')))
    particleSpeed: DPMParticleSpeed     = DPMParticleSpeed.FROM_INJECTION_SPEED
    injectionSpeed: BatchableNumber     = field(default_factory=lambda: BatchableNumber('1'))
    injectorPressure: Function1Scalar   = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('0')))
    dischargeCoeff: Function1Scalar     = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('0')))

    @staticmethod
    def fromElement(e):
        if e is None:
            return ConeInjection()
        return ConeInjection(
            injectorType=DPMConeInjectorType(e.find('injectorType', namespaces=nsmap).text),
            position=Function1Vector.fromElement(e.find('position', namespaces=nsmap)),
            axis=Function1Vector.fromElement(e.find('axis', namespaces=nsmap)),
            outerConeAngle=Function1Scalar.fromElement(e.find('outerConeAngle', namespaces=nsmap)),
            innerConeAngle=Function1Scalar.fromElement(e.find('innerConeAngle', namespaces=nsmap)),
            outerRadius=BatchableNumber.fromElement(e.find('outerRadius', namespaces=nsmap)),
            innerRadius=BatchableNumber.fromElement(e.find('innerRadius', namespaces=nsmap)),
            swirlVelocity=Function1Scalar.fromElement(e.find('swirlVelocity', namespaces=nsmap)),
            particleSpeed=DPMParticleSpeed(e.find('particleSpeed', namespaces=nsmap).text),
            injectionSpeed=BatchableNumber.fromElement(e.find('injectionSpeed', namespaces=nsmap)),
            injectorPressure=Function1Scalar.fromElement(e.find('injectorPressure', namespaces=nsmap)),
            dischargeCoeff=Function1Scalar.fromElement(e.find('dischargeCoeff', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.injectorType.toElement('injectorType'), self.position.toElement('position'), self.axis.toElement('axis'), self.outerConeAngle.toElement('outerConeAngle'), self.innerConeAngle.toElement('innerConeAngle'), self.outerRadius.toElement('outerRadius'), self.innerRadius.toElement('innerRadius'), self.swirlVelocity.toElement('swirlVelocity'), self.particleSpeed.toElement('particleSpeed'), self.injectionSpeed.toElement('injectionSpeed'), self.injectorPressure.toElement('injectorPressure'), self.dischargeCoeff.toElement('dischargeCoeff'))

@dataclass
class ParticleVelocity:
    type: DPMParticleVelocityType   = DPMParticleVelocityType.CONSTANT
    value: Vector                   = field(default_factory=Vector.xUnit)

    @staticmethod
    def fromElement(e):
        return ParticleVelocity(type=DPMParticleVelocityType(e.find('type', namespaces=nsmap).text), value=Vector.fromElement(e.find('value', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, self.type.toElement('type'), self.value.toElement('value'))

@dataclass
class SurfaceInjection:
    particleVelocity: ParticleVelocity  = field(default_factory=ParticleVelocity)
    bcid: str                           = '0'

    @staticmethod
    def fromElement(e):
        if e is None:
            return SurfaceInjection()
        return SurfaceInjection(particleVelocity=ParticleVelocity.fromElement(e.find('particleVelocity', namespaces=nsmap)), bcid=e.find('surface', namespaces=nsmap).text)

    def toElement(self, tag: str):
        return E(tag, self.particleVelocity.toElement('particleVelocity'), E('surface', self.bcid))


# ── New Phase-1 injection types ────────────────────────────────────────────

@dataclass
class SimpleConeInjection:
    """coneInjection: simpler cone without nozzle hydraulics (Fluent users expect this)."""
    position: Function1Vector           = field(default_factory=lambda: Function1Vector(constant=Vector.xUnit()))
    axis: Function1Vector               = field(default_factory=lambda: Function1Vector(constant=Vector.zUnit()))
    thetaInner: Function1Scalar         = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('0')))
    thetaOuter: Function1Scalar         = field(default_factory=lambda: Function1Scalar(constant=BatchableNumber('30')))
    injectionSpeed: BatchableNumber     = field(default_factory=lambda: BatchableNumber('1'))
    flowType: str                       = 'constantVelocity'  # or 'flowRateAndDischarge'

    @staticmethod
    def fromElement(e):
        if e is None:
            return SimpleConeInjection()
        return SimpleConeInjection(
            position=Function1Vector.fromElement(e.find('position', namespaces=nsmap)),
            axis=Function1Vector.fromElement(e.find('axis', namespaces=nsmap)),
            thetaInner=Function1Scalar.fromElement(e.find('thetaInner', namespaces=nsmap)),
            thetaOuter=Function1Scalar.fromElement(e.find('thetaOuter', namespaces=nsmap)),
            injectionSpeed=BatchableNumber.fromElement(e.find('injectionSpeed', namespaces=nsmap)),
            flowType=(e.find('flowType', namespaces=nsmap).text
                      if e.find('flowType', namespaces=nsmap) is not None else 'constantVelocity')
        )

    def toElement(self, tag: str):
        return E(tag,
                 self.position.toElement('position'),
                 self.axis.toElement('axis'),
                 self.thetaInner.toElement('thetaInner'),
                 self.thetaOuter.toElement('thetaOuter'),
                 self.injectionSpeed.toElement('injectionSpeed'),
                 E('flowType', self.flowType))


@dataclass
class PatchFlowRateInjection:
    """patchFlowRateInjection: injection rate tied to patch mass flow."""
    bcid: str                           = '0'
    particleVelocity: ParticleVelocity  = field(default_factory=ParticleVelocity)
    numberDensity: BatchableNumber      = field(default_factory=lambda: BatchableNumber('1'))

    @staticmethod
    def fromElement(e):
        if e is None:
            return PatchFlowRateInjection()
        return PatchFlowRateInjection(
            bcid=e.find('surface', namespaces=nsmap).text if e.find('surface', namespaces=nsmap) is not None else '0',
            particleVelocity=ParticleVelocity.fromElement(e.find('particleVelocity', namespaces=nsmap)) if e.find('particleVelocity', namespaces=nsmap) is not None else ParticleVelocity(),
            numberDensity=BatchableNumber.fromElement(e.find('numberDensity', namespaces=nsmap)) if e.find('numberDensity', namespaces=nsmap) is not None else BatchableNumber('1'),
        )

    def toElement(self, tag: str):
        return E(tag,
                 E('surface', self.bcid),
                 self.particleVelocity.toElement('particleVelocity'),
                 self.numberDensity.toElement('numberDensity'))


@dataclass
class CellZoneInjection:
    """cellZoneInjection: fill a cellZone with particles."""
    cellZone: str                       = ''
    volumeFlowRate: BatchableNumber     = field(default_factory=lambda: BatchableNumber('1e-6'))
    particleVelocity: ParticleVelocity  = field(default_factory=ParticleVelocity)
    numberDensity: BatchableNumber      = field(default_factory=lambda: BatchableNumber('1'))

    @staticmethod
    def fromElement(e):
        if e is None:
            return CellZoneInjection()
        return CellZoneInjection(
            # `.text` is None for `<cellZone/>` -- which is exactly what lxml
            # writes for this field's own default of ''. Coerce on the READ so
            # the model never holds None: `toElement` passes it straight to
            # lxml, which raises TypeError, and that unwinds the whole
            # `updateDPMModel` write rather than just this field. Guarding the
            # write instead would stop the crash and leave None in the model,
            # and every project already saved holds a `<cellZone/>` that must
            # still load.
            cellZone=((e.find('cellZone', namespaces=nsmap).text or '')
                      if e.find('cellZone', namespaces=nsmap) is not None else ''),
            volumeFlowRate=BatchableNumber.fromElement(e.find('volumeFlowRate', namespaces=nsmap)) if e.find('volumeFlowRate', namespaces=nsmap) is not None else BatchableNumber('1e-6'),
            particleVelocity=ParticleVelocity.fromElement(e.find('particleVelocity', namespaces=nsmap)) if e.find('particleVelocity', namespaces=nsmap) is not None else ParticleVelocity(),
            numberDensity=BatchableNumber.fromElement(e.find('numberDensity', namespaces=nsmap)) if e.find('numberDensity', namespaces=nsmap) is not None else BatchableNumber('1'),
        )

    def toElement(self, tag: str):
        return E(tag,
                 E('cellZone', self.cellZone),
                 self.volumeFlowRate.toElement('volumeFlowRate'),
                 self.particleVelocity.toElement('particleVelocity'),
                 self.numberDensity.toElement('numberDensity'))


@dataclass
class InjectorProperties:
    pointInjection: PointInjection              = field(default_factory=PointInjection)
    flowRate: FlowRate                          = field(default_factory=FlowRate)
    surfaceInjection: SurfaceInjection          = field(default_factory=SurfaceInjection)
    coneInjection: ConeInjection                = field(default_factory=ConeInjection)
    simpleConeInjection: SimpleConeInjection    = field(default_factory=SimpleConeInjection)
    patchFlowRateInjection: PatchFlowRateInjection = field(default_factory=PatchFlowRateInjection)
    cellZoneInjection: CellZoneInjection        = field(default_factory=CellZoneInjection)
    lookupTableInjection: LookupTableInjection  = field(default_factory=LookupTableInjection)

    @staticmethod
    def fromElement(e):
        if e is None:
            return InjectorProperties()
        return InjectorProperties(
            pointInjection=PointInjection.fromElement(e.find('pointInjection', namespaces=nsmap)),
            flowRate=FlowRate.fromElement(e.find('flowRate', namespaces=nsmap)),
            surfaceInjection=SurfaceInjection.fromElement(e.find('surfaceInjection', namespaces=nsmap)),
            coneInjection=ConeInjection.fromElement(e.find('coneInjection', namespaces=nsmap)),
            simpleConeInjection=SimpleConeInjection.fromElement(e.find('simpleConeInjection', namespaces=nsmap)),
            patchFlowRateInjection=PatchFlowRateInjection.fromElement(e.find('patchFlowRateInjection', namespaces=nsmap)),
            cellZoneInjection=CellZoneInjection.fromElement(e.find('cellZoneInjection', namespaces=nsmap)),
            lookupTableInjection=LookupTableInjection.fromElement(e.find('lookupTableInjection', namespaces=nsmap)),
        )

    def toElement(self, tag: str):
        return E(tag,
                 self.pointInjection.toElement('pointInjection'),
                 self.flowRate.toElement('flowRate'),
                 self.coneInjection.toElement('coneInjection'),
                 self.surfaceInjection.toElement('surfaceInjection'),
                 self.simpleConeInjection.toElement('simpleConeInjection'),
                 self.patchFlowRateInjection.toElement('patchFlowRateInjection'),
                 self.cellZoneInjection.toElement('cellZoneInjection'),
                 self.lookupTableInjection.toElement('lookupTableInjection'))


@dataclass
class DiameterDistribution:
    type: DPMDiameterDistribution           = DPMDiameterDistribution.UNIFORM
    diameter: BatchableNumber               = field(default_factory=lambda: BatchableNumber('0.0001'))
    minDiameter: BatchableNumber            = field(default_factory=lambda: BatchableNumber('0.0001'))
    maxDiameter: BatchableNumber            = field(default_factory=lambda: BatchableNumber('0.0001'))
    meanDiameter: BatchableNumber           = field(default_factory=lambda: BatchableNumber('0.0001'))
    spreadParameter: BatchableNumber        = field(default_factory=lambda: BatchableNumber('0.0001'))
    stdDeviation: BatchableNumber           = field(default_factory=lambda: BatchableNumber('0.0001'))
    # Phase-1: exponential
    expLambda: BatchableNumber              = field(default_factory=lambda: BatchableNumber('0.0001'))
    # Phase-1: general (tabulated PDF)  — stored as list of [d, pdf_value] pairs as a string
    generalTable: str                       = ''

    @staticmethod
    def fromElement(e):
        if e is None:
            return DiameterDistribution()
        type_el = e.find('type', namespaces=nsmap)
        return DiameterDistribution(
            type=DPMDiameterDistribution(type_el.text) if type_el is not None else DPMDiameterDistribution.UNIFORM,
            diameter=_batchOr(e, 'diameter', '0.0001'),
            minDiameter=_batchOr(e, 'minDiameter', '0.0001'),
            maxDiameter=_batchOr(e, 'maxDiameter', '0.0001'),
            meanDiameter=_batchOr(e, 'meanDiameter', '0.0001'),
            spreadParameter=_batchOr(e, 'spreadParameter', '0.0001'),
            stdDeviation=_batchOr(e, 'stdDeviation', '0.0001'),
            expLambda=_batchOr(e, 'expLambda', '0.0001'),
            generalTable=(e.find('generalTable', namespaces=nsmap).text or '') if e.find('generalTable', namespaces=nsmap) is not None else '',
        )

    def toElement(self, tag: str):
        return E(tag,
                 E('type', self.type.value),
                 self.diameter.toElement('diameter'),
                 self.minDiameter.toElement('minDiameter'),
                 self.maxDiameter.toElement('maxDiameter'),
                 self.meanDiameter.toElement('meanDiameter'),
                 self.spreadParameter.toElement('spreadParameter'),
                 self.stdDeviation.toElement('stdDeviation'),
                 self.expLambda.toElement('expLambda'),
                 E('generalTable', self.generalTable or ''))


@dataclass
class Injection:
    name: str                                   = ''
    type: DPMInjectionType                      = DPMInjectionType.CONE
    injector: InjectorProperties                = field(default_factory=InjectorProperties)
    diameterDistribution: DiameterDistribution  = field(default_factory=DiameterDistribution)

    @staticmethod
    def new():
        return Injection.fromElement(etree.fromstring('''
                <injection xmlns="https://foamflow.org">
                    <name></name>
                    <type>cone</type>
                    <injectorProperties>
                        <pointInjection>
                            <numberOfParticlesPerPoint>100</numberOfParticlesPerPoint>
                            <injectionTime>0</injectionTime>
                            <particleVelocity><x>1</x><y>1</y><z>1</z></particleVelocity>
                            <positions/>
                            <positionsCsvFile></positionsCsvFile>
                        </pointInjection>
                        <flowRate>
                            <specification>particleCount</specification>
                            <particleCount>
                                <parcelPerSecond>100</parcelPerSecond>
                                <numberOfParticlesPerParcel>100</numberOfParticlesPerParcel>
                            </particleCount>
                            <particleVolume>
                                <parcelPerSecond>100</parcelPerSecond>
                                <totalMass>1e-6</totalMass>
                                <volumeFlowRate><type>constant</type><constant>1e-6</constant></volumeFlowRate>
                                <massFlowRate>1e-6</massFlowRate>
                            </particleVolume>
                            <startTime>0</startTime>
                            <stopTime>1</stopTime>
                        </flowRate>
                        <coneInjection>
                            <injectorType>disc</injectorType>
                            <position><type>constant</type><constant><x>1</x><y>1</y><z>1</z></constant></position>
                            <axis><type>constant</type><constant><x>1</x><y>1</y><z>1</z></constant></axis>
                            <outerConeAngle><type>constant</type><constant>30</constant></outerConeAngle>
                            <innerConeAngle><type>constant</type><constant>0</constant></innerConeAngle>
                            <outerRadius>1</outerRadius><innerRadius>0</innerRadius>
                            <swirlVelocity><type>constant</type><constant>0</constant></swirlVelocity>
                            <particleSpeed>fromInjectionSpeed</particleSpeed>
                            <injectionSpeed>1</injectionSpeed>
                            <injectorPressure><type>constant</type><constant>0</constant></injectorPressure>
                            <dischargeCoeff><type>constant</type><constant>0</constant></dischargeCoeff>
                        </coneInjection>
                        <surfaceInjection>
                            <particleVelocity><type>constant</type><value><x>1</x><y>1</y><z>1</z></value></particleVelocity>
                            <surface>0</surface>
                        </surfaceInjection>
                    </injectorProperties>
                    <diameterDistribution>
                        <type>uniform</type>
                        <diameter>0.0001</diameter>
                        <minDiameter>0.0001</minDiameter>
                        <maxDiameter>0.0001</maxDiameter>
                        <meanDiameter>0.0001</meanDiameter>
                        <spreadParameter>0.0001</spreadParameter>
                        <stdDeviation>0.0001</stdDeviation>
                    </diameterDistribution>
                </injection>
                '''))

    @staticmethod
    def fromElement(e):
        return Injection(
            name=e.find('name', namespaces=nsmap).text,
            type=DPMInjectionType(e.find('type', namespaces=nsmap).text),
            injector=InjectorProperties.fromElement(e.find('injectorProperties', namespaces=nsmap)),
            diameterDistribution=DiameterDistribution.fromElement(e.find('diameterDistribution', namespaces=nsmap)))

    def toElement(self, tag: str):
        return E(tag, E('name', self.name), self.type.toElement('type'), self.injector.toElement('injectorProperties'), self.diameterDistribution.toElement('diameterDistribution'))


# ── New v13 Field-Based structures ──

@dataclass
class LagrangianFieldData:
    name: str
    field_class: str
    dimensions: str
    initial_value: str
    source_condition: str = "carrier"
    # v13 Lagrangian per-field patch conditions and `sources` trailer, each an
    # ORDERED list of {'patch'|'model': str, 'type': str, 'coeffs': dict}.
    #
    # Lists, not dicts keyed by patch/model name: the tutorials use keys that
    # are not legal XML element names (`".*"` in a cloud boundaryField), and
    # LagrangianCloudData.toElement serialises dict keys AS element names. A
    # dict here would raise deep in lxml and roll the whole save back.
    boundary_entries: list[dict] = field(default_factory=list)
    source_entries: list[dict] = field(default_factory=list)

    @staticmethod
    def fromElement(e):
        def _entries(tag, key):
            el = e.find(tag, namespaces=nsmap)
            if el is None:
                return []
            def _coeffs_of(parent):
                # Recursive: a source coefficient may itself be a sub-dictionary
                # (`distribution { type RosinRammler; Q 0; ... }`), which is what
                # every distribution-driven field uses.
                out = {}
                for child in parent:
                    tag = child.tag.split('}')[-1]
                    out[tag] = _coeffs_of(child) if len(child) else child.text
                return out

            out = []
            for item in el.findall('entry', namespaces=nsmap):
                coeffs_el = item.find('coeffs', namespaces=nsmap)
                coeffs = _coeffs_of(coeffs_el) if coeffs_el is not None else {}
                out.append({key: _text_or(item.find(key, namespaces=nsmap), ''),
                            'type': _text_or(item.find('type', namespaces=nsmap), ''),
                            'coeffs': coeffs})
            return out

        return LagrangianFieldData(
            name=e.find('name', namespaces=nsmap).text,
            field_class=e.find('class', namespaces=nsmap).text,
            dimensions=e.find('dimensions', namespaces=nsmap).text,
            initial_value=e.find('initialValue', namespaces=nsmap).text,
            source_condition=e.find('sourceCondition', namespaces=nsmap).text,
            boundary_entries=_entries('boundaryEntries', 'patch'),
            source_entries=_entries('sourceEntries', 'model'),
        )

    def toElement(self, tag: str):
        def _entries_el(tag_name, entries, key):
            el = E(tag_name)
            for entry in entries:
                item = E('entry',
                         E(key, str(entry.get(key, ''))),
                         E('type', str(entry.get('type', ''))))
                coeffs = entry.get('coeffs') or {}
                if coeffs:
                    def _coeffs_el(tag_name, d):
                        el2 = E(tag_name)
                        for k, v in d.items():
                            if isinstance(v, dict):
                                el2.append(_coeffs_el(k, v))
                            else:
                                child = E(k)
                                child.text = str(v)
                                el2.append(child)
                        return el2
                    item.append(_coeffs_el('coeffs', coeffs))
                el.append(item)
            return el

        return E(tag,
                 E('name', self.name),
                 E('class', self.field_class),
                 E('dimensions', self.dimensions),
                 E('initialValue', self.initial_value),
                 E('sourceCondition', self.source_condition),
                 _entries_el('boundaryEntries', self.boundary_entries, 'patch'),
                 _entries_el('sourceEntries', self.source_entries, 'model'))

@dataclass
class RawV13Block:
    target_file: str
    content: str

    @staticmethod
    def fromElement(e):
        return RawV13Block(
            target_file=e.find('targetFile', namespaces=nsmap).text,
            content=e.find('content', namespaces=nsmap).text or ""
        )

    def toElement(self, tag: str):
        return E(tag, E('targetFile', self.target_file), E('content', self.content))

def _text_or(el, default: str) -> str:
    """An element's text, or `default` when the element is absent or empty.

    Elements added by a schema bump are absent from every project written
    before it, and a migration can only backfill files it is asked to open --
    a config handed straight to the parser has not been through one.
    """
    if el is None or el.text is None or not el.text.strip():
        return default
    return el.text.strip()


@dataclass
class LagrangianCloudData:
    name: str
    cloud_type: str = "kinematicParcel"
    coupling_mode: str = "twoWayFvModel"
    carrier_region: str = "region0"
    carrier_phase: str = "air"
    material_ref: str = "0"
    fields: list[LagrangianFieldData] = field(default_factory=list)
    physical_properties: dict = field(default_factory=dict)
    lagrangian_models: dict = field(default_factory=dict)
    lagrangian_schemes: dict = field(default_factory=dict)
    lagrangian_solution: dict = field(default_factory=dict)
    raw_blocks: list[RawV13Block] = field(default_factory=list)
    # Per-cloud multiphase parcel composition. Each entry's `mid` gives the
    # material (its phase + OpenFOAM specie name) and `composition` is the
    # parcel-level mass fraction of that specie. The writer groups these by phase
    # into singleMixtureFractionCoeffs (phases + YGasTot0/YLiquidTot0/YSolidTot0).
    composition: list[DropletCompositionMaterial] = field(default_factory=list)
    # Per-cloud particle injections. In a multi-cloud carrier case each cloud
    # injects its own parcels (e.g. the coal/limestone/ash/moisture clouds of
    # simplifiedSiwek each read their own <cloudName>Positions), rather than the
    # legacy global DPMModelManager.injections() list being applied to every
    # cloud. Empty falls back to the global list (single-cloud/legacy path).
    injections: list['Injection'] = field(default_factory=list)
    # Which cloud framework writes this cloud. 'legacyCloudProperties' emits
    # constant/<name>Properties (the pre-v13 layout every particle tutorial
    # except TJunction and stackPlume uses); 'v13Lagrangian' emits the
    # OpenFOAM 13 0/, constant/ and system/ Lagrangian/<name>/ trees plus the
    # activation entry that constructs the cloud. This is a WRITER choice and
    # is deliberately separate from `cloud_type` and from
    # DPMModelManager.particleType(), which classify the physics.
    framework: str = "legacyCloudProperties"

    @staticmethod
    def fromElement(e):
        fields = []
        fields_el = e.find('fields', namespaces=nsmap)
        if fields_el is not None:
            for f in fields_el.findall('field', namespaces=nsmap):
                fields.append(LagrangianFieldData.fromElement(f))

        composition = []
        comp_el = e.find('composition', namespaces=nsmap)
        if comp_el is not None:
            for m in comp_el.findall('material', namespaces=nsmap):
                composition.append(DropletCompositionMaterial.fromElement(m))

        injections = []
        inj_el = e.find('injections', namespaces=nsmap)
        if inj_el is not None:
            for i in inj_el.findall('injection', namespaces=nsmap):
                injections.append(Injection.fromElement(i))

        raw_blocks = []
        blocks_el = e.find('rawV13Blocks', namespaces=nsmap)
        if blocks_el is not None:
            for b in blocks_el.findall('block', namespaces=nsmap):
                raw_blocks.append(RawV13Block.fromElement(b))

        def parse_any(el):
            if el is None:
                return {}
            res = {}
            for child in el:
                tag = child.tag.split('}')[-1]
                if len(child) > 0:
                    res[tag] = parse_any(child)
                else:
                    res[tag] = child.text
            return res

        return LagrangianCloudData(
            name=e.find('name', namespaces=nsmap).text,
            cloud_type=e.find('cloudType', namespaces=nsmap).text,
            coupling_mode=e.find('couplingMode', namespaces=nsmap).text,
            carrier_region=e.find('carrierRegion', namespaces=nsmap).text,
            carrier_phase=e.find('carrierPhase', namespaces=nsmap).text,
            material_ref=e.find('materialRef', namespaces=nsmap).text,
            fields=fields,
            physical_properties=parse_any(e.find('physicalProperties', namespaces=nsmap)),
            lagrangian_models=parse_any(e.find('lagrangianModels', namespaces=nsmap)),
            lagrangian_schemes=parse_any(e.find('lagrangianSchemes', namespaces=nsmap)),
            lagrangian_solution=parse_any(e.find('lagrangianSolution', namespaces=nsmap)),
            raw_blocks=raw_blocks,
            composition=composition,
            injections=injections,
            framework=_text_or(e.find('framework', namespaces=nsmap),
                               'legacyCloudProperties')
        )

    def toElement(self, tag: str):
        fields_el = E('fields')
        fields_el.extend([f.toElement('field') for f in self.fields])

        raw_el = E('rawV13Blocks')
        raw_el.extend([b.toElement('block') for b in self.raw_blocks])

        comp_el = E('composition')
        comp_el.extend([c.toElement('material') for c in self.composition])

        inj_el = E('injections')
        inj_el.extend([i.toElement('injection') for i in self.injections])

        def dict_to_el(tag_name, d):
            el = E(tag_name)
            for k, v in d.items():
                if isinstance(v, dict):
                    el.append(dict_to_el(k, v))
                else:
                    child = E(k)
                    child.text = str(v)
                    el.append(child)
            return el

        return E(tag,
                 E('name', self.name),
                 E('cloudType', self.cloud_type),
                 E('couplingMode', self.coupling_mode),
                 E('carrierRegion', self.carrier_region),
                 E('carrierPhase', self.carrier_phase),
                 E('materialRef', self.material_ref),
                 fields_el,
                 dict_to_el('physicalProperties', self.physical_properties),
                 dict_to_el('lagrangianModels', self.lagrangian_models),
                 dict_to_el('lagrangianSchemes', self.lagrangian_schemes),
                 dict_to_el('lagrangianSolution', self.lagrangian_solution),
                 raw_el,
                 comp_el,
                 inj_el,
                 # LAST, matching the xs:sequence tail (see foamflow.cfg.xsd
                 # cloud type). Emitting it earlier fails schema validation and
                 # rolls the whole save back.
                 E('framework', self.framework))


# ── Core DPM / Lagrangian Model Properties ──

@dataclass
class DPMModelProperties:
    enabled: bool
    default_coupling: str = "twoWayFvModel"
    clouds: list[LagrangianCloudData] = field(default_factory=list)

    @staticmethod
    def fromElement(e):
        clouds = []
        clouds_el = e.find('clouds', namespaces=nsmap)
        if clouds_el is not None:
            for c in clouds_el.findall('cloud', namespaces=nsmap):
                clouds.append(LagrangianCloudData.fromElement(c))
        return DPMModelProperties(
            enabled=xmlToBool(e.find('enabled', namespaces=nsmap).text),
            default_coupling=e.find('defaultCoupling', namespaces=nsmap).text,
            clouds=clouds
        )

    def toElement(self, tag: str):
        clouds_el = E('clouds')
        clouds_el.extend([c.toElement('cloud') for c in self.clouds])
        return E(tag,
                 E('enabled', self.enabled),
                 E('defaultCoupling', self.default_coupling),
                 clouds_el)

    # Compatibility fallbacks so that other views/adapters/tests do not crash:
    @property
    def particleType(self) -> DPMParticleType:
        if not self.enabled or not self.clouds:
            return DPMParticleType.NONE
        # Check cloud type of the first cloud for mapping
        first = self.clouds[0]
        if first.cloud_type == "reactingMulticomponentParcel":
            return DPMParticleType.COMBUSTING
        elif first.cloud_type in ("reactingParcel", "thermodynamicParcel", "sprayParcel"):
            # sprayParcel: evaporating droplets with breakup — needs the same
            # SLG liquids thermo as reacting parcels (aachenBomb C7H16 spray).
            return DPMParticleType.DROPLET
        elif _denseCollisionActive(first):
            return DPMParticleType.DENSE
        else:
            return DPMParticleType.INERT

    @property
    def denseCollisionModel(self) -> str:
        if not self.enabled or not self.clouds:
            return 'dem'

        first = self.clouds[0]
        raw = (
            first.physical_properties.get('collisionModel')
            or first.lagrangian_models.get('collisionModel')
        )

        if not raw:
            if ('mppic' in first.physical_properties or
                    'mppic' in first.lagrangian_models or
                    'packingModel' in first.lagrangian_models or
                    'dampingModel' in first.lagrangian_models or
                    'isotropyModel' in first.lagrangian_models):
                raw = 'mppic'
            elif 'dem' in first.physical_properties or 'dem' in first.lagrangian_models:
                raw = 'dem'
            else:
                raw = 'dem'

        normalized = str(raw).strip().lower()
        if normalized in ('mppic', 'mp-pic', 'mppiccloud'):
            return 'mppic'
        if normalized in ('dem', 'colliding', 'particlecollisions', 'particlecollisionsmodel'):
            return 'dem'
        return str(raw).strip() or 'dem'

    @property
    def inert(self) -> InertProperties:
        # Compatibility fallback pointing to the first cloud's materialRef
        ref = self.clouds[0].material_ref if self.clouds else '0'
        return InertProperties(inertParticle=ref)

    @property
    def droplet(self) -> DropletProperties:
        # Mock composition listing solid/liquid materials
        composition = []
        if self.clouds:
            for c in self.clouds:
                if c.material_ref:
                    composition.append(DropletCompositionMaterial(mid=c.material_ref, composition='1.0'))
        return DropletProperties(composition=composition, temperature=BatchableNumber('300'))

    @property
    def numericalConditions(self) -> NumericalConditions:
        # Backed by the first cloud's physicalProperties (set in the DPM dialog
        # Tracking & Numerics tab); falls back to sensible defaults.
        pp = self.clouds[0].physical_properties if self.clouds else {}
        tracking = (DPMTrackingScheme.ANALYTIC
                    if str(pp.get('trackingScheme', 'linear')).lower() in ('analytic', 'analytical')
                    else DPMTrackingScheme.IMPLICIT)
        return NumericalConditions(
            interactionWithContinuousPhase=True,
            maxParticleCourantNumber=BatchableNumber(str(pp.get('maxCo', '0.3'))),
            DPMIterationInterval=BatchableNumber(str(pp.get('nCorrectors', '10'))),
            nodeBasedAveraging=True,
            trackingScheme=tracking
        )

    @property
    def kinematicModel(self) -> KinematicModel:
        return KinematicModel(
            dragForce=DragForce(DPMDragForce.SPHERICAL, NonSphereDrag(BatchableNumber('0.9')), TomiyamaDrag(BatchableNumber('0.9'), Contamination.NO_CONTAMINATION)),
            liftForce=LiftForce(DPMLiftForce.NONE, TomiyamaLift(BatchableNumber('0.9'))),
            gravity=False,
            pressureGradient=False,
            brownianMotionForce=BrownianMotionForce(True, BatchableNumber('0.9'), False)
        )

    @property
    def turbulentDispersion(self) -> DPMTurbulentDispersion:
        return DPMTurbulentDispersion.NONE

    @property
    def heatTransfer(self) -> HeatTransfer:
        return HeatTransfer(DPMHeatTransferSpeicification.NONE, RanzMarshall(True))

    @property
    def evaporation(self) -> Evaporation:
        return Evaporation(DPMEvaporationModel.NONE, DPMEnthalpyTransferType.ENTHALPY_DIFFENENCE)

    @property
    def combustion(self) -> CombustionProperties:
        return CombustionProperties(DPMDevolatilisationModel.NONE, DPMSurfaceReactionModel.NONE)

    @property
    def dense(self) -> DenseProperties:
        # Backed by the first cloud's physicalProperties (set in the DPM dialog
        # Dense Particle settings); falls back to dataclass defaults.
        pp = self.clouds[0].physical_properties if self.clouds else {}
        lm = self.clouds[0].lagrangian_models if self.clouds else {}
        d = DenseProperties()
        d.collisionModel = str(pp.get('collisionModel', d.collisionModel))
        if 'youngsModulus' in pp:
            d.youngModulus = BatchableNumber(str(pp['youngsModulus']))
        if 'poissonsRatio' in pp:
            d.poissonsRatio = BatchableNumber(str(pp['poissonsRatio']))
        if 'restitutionCoeff' in pp:
            d.restitutionCoeff = BatchableNumber(str(pp['restitutionCoeff']))
        if 'frictionCoeff' in pp:
            d.frictionCoeff = BatchableNumber(str(pp['frictionCoeff']))
        d.packingModel = str(pp.get('packingModel', lm.get('packingModel', d.packingModel)))
        d.dampingModel = str(pp.get('dampingModel', lm.get('dampingModel', d.dampingModel)))
        d.isotropyModel = str(pp.get('isotropyModel', lm.get('isotropyModel', d.isotropyModel)))
        return d


class DPMModelManager:
    @staticmethod
    def isModelOn() -> bool:
        props = DPMModelManager.properties()
        return props.enabled

    @staticmethod
    def particleType() -> DPMParticleType:
        props = DPMModelManager.properties()
        return props.particleType

    @staticmethod
    def denseCollisionModel() -> str:
        props = DPMModelManager.properties()
        return props.denseCollisionModel

    @staticmethod
    def properties() -> DPMModelProperties:
        el = coredb.CoreDB().getElement(DPM_MODELS_XPATH)
        return DPMModelProperties.fromElement(el)

    @staticmethod
    def injections() -> list[Injection]:
        el = coredb.CoreDB().getElement(DPM_MODELS_XPATH).find('injections', namespaces=nsmap)
        if el is None:
            return []
        return [Injection.fromElement(e) for e in el]

    @staticmethod
    def inertParticle() -> str:
        props = DPMModelManager.properties()
        return props.inert.inertParticle

    @staticmethod
    def dropletCompositionMaterials() -> list[str]:
        """Every material the clouds' parcel thermo needs SLG data for:
        each cloud's material_ref PLUS its per-cloud composition materials
        (a coal cloud's liquid H2O / solid ash live in cloud.composition,
        not material_ref — without them the SLG liquids/solids tables come
        out empty and phaseProperties::reorder aborts)."""
        props = DPMModelManager.properties()
        mids: list[str] = []
        for c in props.clouds:
            if c.material_ref and c.material_ref not in mids:
                mids.append(c.material_ref)
            for m in getattr(c, 'composition', []) or []:
                if m.mid and m.mid not in mids:
                    mids.append(m.mid)
        return mids

    @staticmethod
    def updateDPMModel(db, properties: DPMModelProperties, injections=None):
        dpmModels = db.getElement(DPM_MODELS_XPATH)

        if injections is not None:
            injectionsElement = E('injections')
            injectionsElement.extend([i.toElement('injection') for i in injections])
        else:  # not modified - preserve what is currently stored
            injectionsElement = dpmModels.find('injections', namespaces=nsmap)
            if injectionsElement is None:
                injectionsElement = E('injections')

        dpmModels.clear()
        new_el = properties.toElement('DPMModels')
        for child in new_el:
            dpmModels.append(child)
        dpmModels.append(injectionsElement)
        db.increaseConfigCount()

    @staticmethod
    def turnOff(meshUpdated=False):
        props = DPMModelManager.properties()
        props.enabled = False
        DPMModelManager.updateDPMModel(coredb.CoreDB(), props)

    @staticmethod
    def clearDropletComposition(db):
        pass

    @staticmethod
    def removeInertParticle(db):
        pass

    @staticmethod
    def getDefaultPatchInteractionType(type_: BoundaryType) -> PatchInteractionType:
        if type_ in [BoundaryType.WALL, BoundaryType.THERMO_COUPLED_WALL, BoundaryType.SYMMETRY]:
            return PatchInteractionType.REFLECT
        return PatchInteractionType.ESCAPE
