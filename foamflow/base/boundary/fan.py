#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.base.file_data_manager import TableDataForFileDB
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import boolToXml


@dataclass
class Fan:
    reverseDirection: bool          = False
    fanCurve: TableDataForFileDB    = None
    jumpSpecification: str          = 'fanCurve'
    pressureJump: str               = '0'

    def applyToDB(self, db, bcid):
        self.applyCoupleConditionToDB(db, bcid)

        if self.fanCurve is not None:
            self.fanCurve.applyToDB(db, bcid)

    def applyCoupleConditionToDB(self, db, bcid):
        xpath = BoundaryDB.getXPath(bcid)

        db.setValue(xpath + '/fan/reverseDirection', boolToXml(self.reverseDirection))
        # Optional leaves (minOccurs=0): seed the pair on first use, since an
        # element that is not there cannot be setValue'd.
        if db.exists(xpath + '/fan/jumpSpecification'):
            db.setValue(xpath + '/fan/jumpSpecification', self.jumpSpecification)
            db.setValue(xpath + '/fan/pressureJump', str(self.pressureJump))
        elif self.jumpSpecification != 'fanCurve':
            db.addElementFromString(
                xpath + '/fan',
                '<jumpSpecification xmlns="https://foamflow.org">'
                f'{self.jumpSpecification}</jumpSpecification>')
            db.addElementFromString(
                xpath + '/fan',
                '<pressureJump xmlns="https://foamflow.org">'
                f'{self.pressureJump}</pressureJump>')
        if self.fanCurve is not None:
            self.fanCurve.applyToDB(db, bcid)
