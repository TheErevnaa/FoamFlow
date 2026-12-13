#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass, field
from enum import Enum

from foamflow.base.base import SpatialScalarList, TemporalScalarList
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import nsmap


class TemperatureProfile(Enum):
    CONSTANT = 'constant'
    SPATIAL_DISTRIBUTION = 'spatialDistribution'
    TEMPORAL_DISTRIBUTION = 'temporalDistribution'
    OUTLET_MAPPED = 'outletMappedUniformInlet'  # GAP-V03-34


class TemperatureTemporalDistributionSpecification(Enum):
    PIECEWISE_LINEAR = 'piecewiseLinear'
    POLYNOMIAL = 'polynomial'


@dataclass
class TemperatureTemporalDistribution:
    specification: TemperatureTemporalDistributionSpecification = TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR
    piecewiseLinear: TemporalScalarList                         = field(default_factory=TemporalScalarList.default)
    polynomial: str                                             = '0'   # inputNumberListType in baram.cfd.xsd


@dataclass
class BoundaryTemperature:
    profile: TemperatureProfile                             = TemperatureProfile.CONSTANT
    constant: str                                           = '300'
    spatialDistribution: SpatialScalarList                  = field(default_factory=SpatialScalarList.default)
    temporalDistribution: TemperatureTemporalDistribution   = field(default_factory=TemperatureTemporalDistribution)
    outletPatch: str                                        = ''    # GAP-V03-34

    def applyToDB(self, db, bcid):
        xpath = BoundaryDB.getXPath(bcid) + '/temperature'
        element = db.getElement(xpath)

        db.setValue(xpath + '/profile', self.profile.value)
        if self.profile == TemperatureProfile.CONSTANT:
            db.setValue(xpath + '/constant', self.constant)
        elif self.profile == TemperatureProfile.OUTLET_MAPPED:  # GAP-V03-34
            db.setValue(xpath + '/constant', self.constant)
            if db.exists(xpath + '/outletPatch'):
                db.setValue(xpath + '/outletPatch', self.outletPatch)
            else:
                db.addElementFromString(
                    xpath, f'<outletPatch xmlns="https://foamflow.org">{self.outletPatch}</outletPatch>')
        elif self.profile == TemperatureProfile.SPATIAL_DISTRIBUTION:
            if self.spatialDistribution is not None:
                old = element.find('spatialDistribution', namespaces=nsmap)
                new = self.spatialDistribution.toElement('spatialDistribution')
                element.replace(old, new)
        elif self.profile == TemperatureProfile.TEMPORAL_DISTRIBUTION:
            db.setValue(xpath + '/temporalDistribution/specification',
                        self.temporalDistribution.specification.value)
            if self.temporalDistribution.specification == TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR:
                if self.temporalDistribution.piecewiseLinear is not None:
                    temporalDistributionElement = element.find('temporalDistribution', namespaces=nsmap)
                    old = temporalDistributionElement.find('piecewiseLinear', namespaces=nsmap)
                    new = self.temporalDistribution.piecewiseLinear.toElement('piecewiseLinear')
                    temporalDistributionElement.replace(old, new)
            elif self.temporalDistribution.specification == TemperatureTemporalDistributionSpecification.POLYNOMIAL:
                if self.temporalDistribution.polynomial is not None:
                    db.setValue(xpath + '/temporalDistribution/polynomial', self.temporalDistribution.polynomial)
