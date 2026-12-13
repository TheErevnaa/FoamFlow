#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.base import BatchableNumber, Function1Scalar
from foamflow.base.material.material import Phase
from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.dictionary_helper import DictionaryHelper


class SurfaceTensionDB:
    MODEL_CONSTANT = 'constant'
    MODEL_LIQUID_PROPERTIES = 'liquidProperties'
    MODEL_TEMPERATURE_DEPENDENT = 'temperatureDependent'

    @staticmethod
    def xpath(rname: str, mid1: str, mid2: str) -> str:
        return (
            RegionDB.getXPath(rname)
            + f'/phaseInteractions/surfaceTensions/surfaceTension[mid="{mid1}"][mid="{mid2}"]'
        )

    @staticmethod
    def _db(db=None):
        return db if db is not None else coredb.CoreDB()

    @staticmethod
    def _default_liquid_phase(mid1: str, mid2: str) -> str:
        for mid in (mid1, mid2):
            try:
                if MaterialDB.getPhase(mid) == Phase.LIQUID:
                    return str(mid)
            except Exception:
                pass
        return str(mid1)

    @staticmethod
    def ensure(db, rname: str, mid1: str, mid2: str):
        xpath = SurfaceTensionDB.xpath(rname, mid1, mid2)
        if not db.exists(xpath):
            parent = RegionDB.getXPath(rname) + '/phaseInteractions/surfaceTensions'
            db.addElementFromString(
                parent,
                (
                    '<surfaceTension xmlns="https://foamflow.org">'
                    f'<mid>{mid1}</mid><mid>{mid2}</mid><value>0</value>'
                    '<model>constant</model>'
                    f'<liquidPhase>{SurfaceTensionDB._default_liquid_phase(mid1, mid2)}</liquidPhase>'
                    '<temperatureDependent><type>constant</type><constant>0.07</constant><table/></temperatureDependent>'
                    '</surfaceTension>'
                ),
            )
            return

        if not db.exists(xpath + '/model'):
            db.addElementFromString(xpath, '<model xmlns="https://foamflow.org">constant</model>')
        if not db.exists(xpath + '/liquidPhase'):
            db.addElementFromString(
                xpath,
                f'<liquidPhase xmlns="https://foamflow.org">{SurfaceTensionDB._default_liquid_phase(mid1, mid2)}</liquidPhase>',
            )
        if not db.exists(xpath + '/temperatureDependent'):
            value = SurfaceTensionDB.getConstant(rname, mid1, mid2, db) or '0.07'
            db.addElementFromString(
                xpath,
                (
                    '<temperatureDependent xmlns="https://foamflow.org">'
                    f'<type>constant</type><constant>{value}</constant><table/>'
                    '</temperatureDependent>'
                ),
            )

    @staticmethod
    def hasModel(rname: str, mid1: str, mid2: str, db=None) -> bool:
        db = SurfaceTensionDB._db(db)
        return db.exists(SurfaceTensionDB.xpath(rname, mid1, mid2) + '/model')

    @staticmethod
    def getModel(rname: str, mid1: str, mid2: str, db=None) -> str:
        db = SurfaceTensionDB._db(db)
        xpath = SurfaceTensionDB.xpath(rname, mid1, mid2) + '/model'
        return db.getValue(xpath) if db.exists(xpath) else SurfaceTensionDB.MODEL_CONSTANT

    @staticmethod
    def setModel(db, rname: str, mid1: str, mid2: str, model: str):
        SurfaceTensionDB.ensure(db, rname, mid1, mid2)
        db.setValue(SurfaceTensionDB.xpath(rname, mid1, mid2) + '/model', model or SurfaceTensionDB.MODEL_CONSTANT)

    @staticmethod
    def getConstant(rname: str, mid1: str, mid2: str, db=None) -> str:
        db = SurfaceTensionDB._db(db)
        xpath = SurfaceTensionDB.xpath(rname, mid1, mid2) + '/value'
        return db.getValue(xpath) if db.exists(xpath) else '0'

    @staticmethod
    def setConstant(db, rname: str, mid1: str, mid2: str, value: str):
        SurfaceTensionDB.ensure(db, rname, mid1, mid2)
        db.setValue(SurfaceTensionDB.xpath(rname, mid1, mid2) + '/value', value)

    @staticmethod
    def getLiquidPhase(rname: str, mid1: str, mid2: str, db=None) -> str:
        db = SurfaceTensionDB._db(db)
        xpath = SurfaceTensionDB.xpath(rname, mid1, mid2) + '/liquidPhase'
        if db.exists(xpath):
            return db.getValue(xpath)
        return SurfaceTensionDB._default_liquid_phase(mid1, mid2)

    @staticmethod
    def setLiquidPhase(db, rname: str, mid1: str, mid2: str, liquid_mid: str):
        SurfaceTensionDB.ensure(db, rname, mid1, mid2)
        db.setValue(SurfaceTensionDB.xpath(rname, mid1, mid2) + '/liquidPhase', liquid_mid)

    @staticmethod
    def getTemperatureDependent(rname: str, mid1: str, mid2: str, db=None) -> Function1Scalar:
        db = SurfaceTensionDB._db(db)
        xpath = SurfaceTensionDB.xpath(rname, mid1, mid2) + '/temperatureDependent'
        if db.exists(xpath):
            return Function1Scalar.fromElement(db.getElement(xpath))
        return Function1Scalar(constant=BatchableNumber(SurfaceTensionDB.getConstant(rname, mid1, mid2, db)))

    @staticmethod
    def setTemperatureDependent(db, rname: str, mid1: str, mid2: str, value: Function1Scalar):
        SurfaceTensionDB.ensure(db, rname, mid1, mid2)
        db.replaceElement(
            SurfaceTensionDB.xpath(rname, mid1, mid2) + '/temperatureDependent',
            value.toElement('temperatureDependent'),
        )

    @staticmethod
    def buildOpenFoamModel(rname: str, mid1: str, mid2: str, db=None, force_model: bool = False):
        db = SurfaceTensionDB._db(db)
        if not force_model and not SurfaceTensionDB.hasModel(rname, mid1, mid2, db):
            return SurfaceTensionDB.getConstant(rname, mid1, mid2, db)

        model = SurfaceTensionDB.getModel(rname, mid1, mid2, db)
        if model == SurfaceTensionDB.MODEL_LIQUID_PROPERTIES:
            phase_mid = SurfaceTensionDB.getLiquidPhase(rname, mid1, mid2, db)
            return {
                'type': 'liquidProperties',
                'phase': MaterialDB.getOpenfoamName(phase_mid),
            }
        if model == SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT:
            fn = SurfaceTensionDB.getTemperatureDependent(rname, mid1, mid2, db)
            return {
                'type': 'temperatureDependent',
                'sigma': DictionaryHelper().function1ScalarValue(fn),
            }
        return {
            'type': 'constant',
            'sigma': SurfaceTensionDB.getConstant(rname, mid1, mid2, db),
        }
