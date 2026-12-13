#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField

from enum import Enum

from foamflow.base.base import SimpleSheetData
from foamflow.base.base import SpatialVectorList, TemporalScalarList, TemporalVectorList
from foamflow.base.xml_helper import Vector
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import E


class VelocitySpecification(Enum):
    COMPONENT = 'component'
    MAGNITUDE = 'magnitudeNormal'


class VelocityProfile(Enum):
    CONSTANT = 'constant'
    SPATIAL_DISTRIBUTION = 'spatialDistribution'
    TEMPORAL_DISTRIBUTION = 'temporalDistribution'
    TURBULENT_INLET = 'turbulentInlet'
    MAPPED_INTERNAL_VALUE = 'mappedInternalValue'
    # External mapped boundary data (timeVaryingMappedFixedValue reading
    # constant/boundaryData), e.g. pitzDailySteadyExperimentalInlet.
    EXTERNAL_MAPPED = 'externalMapped'
    # Coded (expression) inlet: codedFixedValue (patch-field C++, e.g. pipeCyclic
    # swirl) or a coded uniformFixedValue (time function, e.g. pitzDailyPulse).
    CODED = 'coded'
    # Euler-Euler only: the continuous phase's superficial inlet velocity, applied
    # as interstitialInletVelocity (U = inletVelocity / alpha), e.g. fluidisedBed.
    INTERSTITIAL_INLET_VELOCITY = 'interstitialInletVelocity'
    # GAP-JOIN-3: mappedValue, the field sampled on the patch a `mapped` mesh patch
    # names (mappedValueFvPatchField.C:121-150), e.g. multiphaseEuler/Grossetete.
    MAPPED_VALUE = 'mappedValue'
    # GAP-V03-27 / GAP-V03-28: the neighbour patch's flow rate as a normal velocity,
    # and the neighbour's velocity and flux; both need a mapped mesh patch.
    MAPPED_FLOW_RATE_VELOCITY = 'mappedFlowRateVelocity'
    MAPPED_VELOCITY_FLUX = 'mappedVelocityFlux'


class CodedType(Enum):
    # Patch-field coded BC: `codedFixedValue { name; code #{..#}; value; }`.
    CODED_FIXED_VALUE = 'codedFixedValue'
    # Uniform (spatially-constant) coded Function1: `uniformFixedValue
    # { uniformValue coded; name; codeInclude #{..#}; code #{..#}; }`.
    UNIFORM_CODED = 'uniformCoded'


class CoordinateSystem(Enum):
    CARTESIAN = 'cartesian'
    LOCAL_CYLINDRICAL = 'localCylindrical'


@dataclass
class CartesianTemporalDistribution:
    piecewiseLinear: TemporalVectorList = dataClassField(default_factory=TemporalVectorList.default)

    def toElement(self):
        return E('temporalDistribution',
                    E('specification', 'piecewiseLinear'),
                    self.piecewiseLinear.toElement('piecewiseLinear'))


@dataclass
class VelocityComponentCartesian:
    profile: VelocityProfile                                = VelocityProfile.CONSTANT
    constant: Vector                                        = dataClassField(default_factory=Vector.xUnit)
    spatialDistribution: SpatialVectorList                  = dataClassField(default_factory=SpatialVectorList.default)
    temporalDistribution: CartesianTemporalDistribution     = dataClassField(default_factory=CartesianTemporalDistribution)
    # LES synthetic-eddy inlet (turbulentInlet): the `constant` vector is the mean
    # reference velocity; fluctuationScale is the per-component RMS fraction.
    fluctuationScale: Vector                                = dataClassField(default_factory=Vector.zero)
    # Recycling / developed inlet (mappedInternalValue): `constant` is the target
    # average; mappedInterpolationScheme is the sampling scheme (e.g. cell).
    mappedInterpolationScheme: str                          = 'cell'
    # Sampling offset from each inlet face into the domain, written as
    # `offset` (FF-P006: without it v13 finds no mapper on a plain patch).
    mappedOffset: Vector                                    = dataClassField(default_factory=Vector.zero)
    # GAP-V08-9: mappedValue `setAverage`; on, `constant` is written as `average`.
    mappedSetAverage: bool                                  = False
    # Coded (expression) inlet: the C++ body is domain input in a labelled widget,
    # not a raw patchField dictionary. codedType selects the emitted BC shape.
    codedType: str                                          = CodedType.CODED_FIXED_VALUE.value
    codedName: str                                          = ''
    codeInclude: str                                        = ''
    code: str                                               = ''

    def toElement(self):
        return E('component',
                    E('profile', self.profile),
                    self.constant.toElement('constant'),
                    self.spatialDistribution.toElement('spatialDistribution'),
                    self.temporalDistribution.toElement(),
                    self.fluctuationScale.toElement('fluctuationScale'),
                    E('mappedInterpolationScheme', self.mappedInterpolationScheme),
                    self.mappedOffset.toElement('mappedOffset'),
                    E('coded',
                        E('type', self.codedType),
                        E('name', self.codedName),
                        E('codeInclude', self.codeInclude),
                        E('code', self.code)))


@dataclass
class MagnitudeTemporalDistribution:
    piecewiseLinear: TemporalScalarList = dataClassField(default_factory=TemporalScalarList.default)

    def toElement(self):
        return E('temporalDistribution',
                 E('specification', 'piecewiseLinear'),
                 self.piecewiseLinear.toElement('piecewiseLinear'))


@dataclass
class VelocityMagnitude:
    profile: VelocityProfile                            = VelocityProfile.CONSTANT
    constant: str                                       = '1'
    temporalDistribution: MagnitudeTemporalDistribution = dataClassField(default_factory=MagnitudeTemporalDistribution)

    def toElement(self):
        return E('magnitudeNormal',
                    E('profile', self.profile),
                    E('constant', self.constant),
                    self.temporalDistribution.toElement())


@dataclass
class LocalCylindricalConstant:
    axialVelocity: str  = '0'
    radialVelocity: str = '0'
    angularSpeed: str   = '0'

    def toElement(self):
        return E('constant',
                    E('axialVelocity', self.axialVelocity),
                    E('radialVelocity', self.radialVelocity),
                    E('angularSpeed', self.angularSpeed))


class LocalCylindricalTemporalDistribution(SimpleSheetData):
    columns = ['t', 'u', 'v', 'omega']


@dataclass
class VelocityLocalCylindrical:
    profile: VelocityProfile                                    = VelocityProfile.CONSTANT
    constant: LocalCylindricalConstant                          = dataClassField(default_factory=LocalCylindricalConstant)
    temporalDistribution: LocalCylindricalTemporalDistribution  = dataClassField(default_factory=LocalCylindricalTemporalDistribution.default)
    axisOrigin: Vector                                          = dataClassField(default_factory=Vector.zero)
    axisDirection: Vector                                       = dataClassField(default_factory=Vector.zUnit)

    def toElement(self):
        return E('localCylindrical',
                    E('profile', self.profile),
                    self.constant.toElement(),
                    self.temporalDistribution.toElement('temporalDistribution'),
                    self.axisOrigin.toElement('axisOrigin'),
                    self.axisDirection.toElement('axisDirection'))


@dataclass
class InletVelocity:
    specificationMethod: VelocitySpecification  = VelocitySpecification.MAGNITUDE
    coordinateSystem: CoordinateSystem          = CoordinateSystem.CARTESIAN
    component: VelocityComponentCartesian       = dataClassField(default_factory=VelocityComponentCartesian)
    magnitude: VelocityMagnitude                = dataClassField(default_factory=VelocityMagnitude)
    localCylindrical: VelocityLocalCylindrical  = dataClassField(default_factory=VelocityLocalCylindrical)

    def applyToDB(self, db, bcid):
        xpath = BoundaryDB.getXPath(bcid) + '/velocityInlet/velocity'

        db.setValue(xpath + '/specification', self.specificationMethod.value)
        db.setValue(xpath + '/coordinateSystem', self.coordinateSystem.value)

        if self.specificationMethod == VelocitySpecification.MAGNITUDE:
            db.setValue(xpath + '/magnitudeNormal/profile', self.magnitude.profile.value)
            if self.magnitude.profile == VelocityProfile.CONSTANT:
                db.setValue(xpath + '/magnitudeNormal/constant', self.magnitude.constant)
            elif self.magnitude.profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                if self.magnitude.temporalDistribution.piecewiseLinear is not None:
                    db.replaceElement(xpath + '/magnitudeNormal/temporalDistribution/piecewiseLinear',
                                      self.magnitude.temporalDistribution.piecewiseLinear.toElement('piecewiseLinear'))
        elif self.coordinateSystem == CoordinateSystem.CARTESIAN:
            db.setValue(xpath + '/component/profile', self.component.profile.value)
            # R2-fix2 I (WB-004): interstitialInletVelocity reads its
            # superficial inletVelocity from component/constant too.
            if self.component.profile in (VelocityProfile.CONSTANT,
                                          VelocityProfile.INTERSTITIAL_INLET_VELOCITY):
                db.replaceElement(xpath + '/component/constant', self.component.constant.toElement('constant'))
            elif self.component.profile == VelocityProfile.SPATIAL_DISTRIBUTION:
                if self.component.spatialDistribution is not None:
                    db.replaceElement(xpath + '/component/spatialDistribution',
                                      self.component.spatialDistribution.toElement('spatialDistribution'))
            elif self.component.profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                if self.component.temporalDistribution.piecewiseLinear is not None:
                    db.replaceElement(xpath + '/component/temporalDistribution/piecewiseLinear',
                                      self.component.temporalDistribution.piecewiseLinear.toElement('piecewiseLinear'))
            elif self.component.profile == VelocityProfile.TURBULENT_INLET:
                db.replaceElement(xpath + '/component/constant', self.component.constant.toElement('constant'))
                # Optional leaf: a project saved before it existed lacks it.
                scale = self.component.fluctuationScale.toElement('fluctuationScale')
                if db.exists(xpath + '/component/fluctuationScale'):
                    db.replaceElement(xpath + '/component/fluctuationScale', scale)
                else:
                    db.addElement(xpath + '/component', scale)
            elif self.component.profile == VelocityProfile.MAPPED_INTERNAL_VALUE:
                db.replaceElement(xpath + '/component/constant', self.component.constant.toElement('constant'))
                # Optional leaf: a project saved before it existed lacks it.
                if db.exists(xpath + '/component/mappedInterpolationScheme'):
                    db.setValue(xpath + '/component/mappedInterpolationScheme',
                                self.component.mappedInterpolationScheme)
                else:
                    db.addElement(xpath + '/component',
                                  E('mappedInterpolationScheme',
                                    self.component.mappedInterpolationScheme))
                # Optional leaf: a project saved before it existed lacks it.
                offset = self.component.mappedOffset.toElement('mappedOffset')
                if db.exists(xpath + '/component/mappedOffset'):
                    db.replaceElement(xpath + '/component/mappedOffset', offset)
                else:
                    db.addElement(xpath + '/component', offset)
            elif self.component.profile == VelocityProfile.MAPPED_VALUE:
                db.replaceElement(xpath + '/component/constant', self.component.constant.toElement('constant'))
                # Optional leaf: a project saved before it existed lacks it.
                flag = 'true' if self.component.mappedSetAverage else 'false'
                if db.exists(xpath + '/component/mappedSetAverage'):
                    db.setValue(xpath + '/component/mappedSetAverage', flag)
                else:
                    db.addElement(xpath + '/component', E('mappedSetAverage', flag))
            elif self.component.profile in (VelocityProfile.MAPPED_FLOW_RATE_VELOCITY,
                                            VelocityProfile.MAPPED_VELOCITY_FLUX):
                # the constant only seeds `value`
                db.replaceElement(xpath + '/component/constant', self.component.constant.toElement('constant'))
            elif self.component.profile == VelocityProfile.CODED:
                db.setValue(xpath + '/component/coded/type', self.component.codedType)
                db.setValue(xpath + '/component/coded/name', self.component.codedName)
                db.setValue(xpath + '/component/coded/codeInclude', self.component.codeInclude)
                db.setValue(xpath + '/component/coded/code', self.component.code)
        else:
            db.setValue(xpath + '/localCylindrical/profile', self.localCylindrical.profile.value)
            if self.localCylindrical.profile == VelocityProfile.CONSTANT:
                db.setValue(xpath + '/localCylindrical/constant/axialVelocity',
                            self.localCylindrical.constant.axialVelocity)
                db.setValue(xpath + '/localCylindrical/constant/radialVelocity',
                            self.localCylindrical.constant.radialVelocity)
                db.setValue(xpath + '/localCylindrical/constant/angularSpeed',
                            self.localCylindrical.constant.angularSpeed)
            elif self.localCylindrical.profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                if self.localCylindrical.temporalDistribution is not None:
                    db.replaceElement(xpath + '/localCylindrical/temporalDistribution',
                                      self.localCylindrical.temporalDistribution.toElement('temporalDistribution'))

            db.replaceElement(xpath + '/localCylindrical/axisOrigin',
                              self.localCylindrical.axisOrigin.toElement('axisOrigin'))
            db.replaceElement(xpath + '/localCylindrical/axisDirection',
                              self.localCylindrical.axisDirection.toElement('axisDirection'))

    def toElement(self):
        return E('velocity',
                    E('specification', self.specificationMethod),
                    E('coordinateSystem', self.coordinateSystem),
                    self.component.toElement(),
                    self.magnitude.toElement(),
                    self.localCylindrical.toElement())


@dataclass
class VelocityInlet:
    velocity: InletVelocity = dataClassField(default_factory=InletVelocity)

    def applyToDB(self, db, bcid):
        self.velocity.applyToDB(db, bcid)

    def toElement(self):
        return self.velocity.toElement()
