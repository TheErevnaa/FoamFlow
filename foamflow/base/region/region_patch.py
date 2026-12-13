#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.base.region.region_data import RegionInitialization
from foamflow.coredb.region_db import RegionDB


@dataclass
class RegionInitializationPatch:
    rname: str

    patch: RegionInitialization

    def applyToDB(self, db):
        path = RegionDB.getXPath(self.rname) + '/initialization/initialValues'

        initialValues = self.patch.initialValues
        db.setValue(path + '/velocity/x', str(initialValues.velocity.x))
        db.setValue(path + '/velocity/y', str(initialValues.velocity.y))
        db.setValue(path + '/velocity/z', str(initialValues.velocity.z))
        db.setValue(path + '/pressure', initialValues.pressure)
        db.setValue(path + '/temperature', initialValues.temperature)
        db.setValue(path + '/scaleOfVelocity', initialValues.scaleOfVelocity)
        db.setValue(path + '/turbulentIntensity', initialValues.turbulentIntensity)
        db.setValue(path + '/turbulentViscosity', initialValues.turbulentViscosity)
        db.setValue(path + '/intermittency', initialValues.intermittency)
        db.setValue(path + '/momentumThicknessRe', initialValues.momentumThicknessRe)
        # Optional element (minOccurs=0): projects created before it existed have
        # no such leaf, so create it on first write instead of failing the save.
        try:
            db.setValue(path + '/reynoldsStress', initialValues.reynoldsStress)
        except LookupError:
            # A5-04: absent already means the default 0 ("derive"); creating it
            # on an unedited save bumped configCount ("Changed Not Applied").
            if str(initialValues.reynoldsStress).strip() not in ('', '0'):
                db.addElementFromString(
                    path, f'<reynoldsStress xmlns="https://foamflow.org">'
                          f'{initialValues.reynoldsStress}</reynoldsStress>')
