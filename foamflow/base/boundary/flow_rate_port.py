#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from enum import Enum

from foamflow.coredb.coredb import _CoreDB


class FlowRateSpecification(Enum):
    VOLUME_FLOW_RATE = 'volumeFlowRate'
    MASS_FLOW_RATE = 'massFlowRate'
    # flowRateInletVelocity's third parameterisation: a mean normal VELOCITY
    # instead of a rate (venturiTube).
    MEAN_VELOCITY = 'meanVelocity'


@dataclass
class BoundaryFlowRate:
    specification: FlowRateSpecification
    volumeFlowRate: str = None
    massFlowRate: str   = None
    meanVelocity: str   = None
    # Optional shape applied to the mean: laminarBL / turbulentBL. None or
    # 'constant' means a uniform profile.
    profile: str        = None

    def applyToDBByPath(self, db: _CoreDB, parentPath: str):
        xpath = parentPath + '/flowRate'
        db.setValue(xpath + '/specification', self.specification.value)
        if self.specification == FlowRateSpecification.VOLUME_FLOW_RATE:
            db.setValue(xpath + '/volumeFlowRate', self.volumeFlowRate)
        elif self.specification == FlowRateSpecification.MASS_FLOW_RATE:
            db.setValue(xpath + '/massFlowRate', self.massFlowRate)
        elif self.specification == FlowRateSpecification.MEAN_VELOCITY:
            db.setValue(xpath + '/meanVelocity', self.meanVelocity)
        if self.profile is not None:
            # minOccurs=0, and absent means a uniform profile. Writing it blind
            # raised LookupError on every project predating the element, which
            # took the entire inlet save down with it and showed nothing.
            _pp = xpath + '/profile'
            if db.exists(_pp):
                db.setValue(_pp, self.profile)
            elif self.profile not in ('constant', ''):
                db.addElementFromString(
                    xpath,
                    '<profile xmlns="https://foamflow.org">'
                    f'{self.profile}</profile>')
