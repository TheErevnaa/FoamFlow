#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
from foamflow.coredb import coredb


class SolidAnalysisType(Enum):
    THERMAL = 'thermal'         # CHT — existing
    STRUCTURAL = 'structural'   # solidDisplacement — NEW


class StructuralDB(object):
    XPATH = '/models/structuralModels'

    @classmethod
    def getSolidAnalysisType(cls) -> SolidAnalysisType:
        val = coredb.CoreDB().getValue(cls.XPATH + '/analysisType')
        try:
            return SolidAnalysisType(val)
        except ValueError:
            return SolidAnalysisType.THERMAL

    @classmethod
    def isStructuralAnalysis(cls) -> bool:
        return cls.getSolidAnalysisType() == SolidAnalysisType.STRUCTURAL

    @classmethod
    def isThermalStressEnabled(cls) -> bool:
        val = coredb.CoreDB().getValue(cls.XPATH + '/thermalStress')
        return val in ('yes', 'true')

    @classmethod
    def isPlaneStress(cls) -> bool:
        val = coredb.CoreDB().getValue(cls.XPATH + '/planeStress')
        return val in ('yes', 'true')
