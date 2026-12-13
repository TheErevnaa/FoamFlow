#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from foamflow.coredb import coredb


class SolverType(Enum):
    PRESSURE_BASED = 'pressureBased'


class SolverAlgorithm(Enum):
    PRESSURE_BASED = 'pressure_based'
    DENSITY_BASED = 'density_based'


class GeneralDB:
    GENERAL_XPATH = '/general'
    OPERATING_CONDITIONS_XPATH = '/general/operatingConditions'

    @classmethod
    def isTimeTransient(cls):
        return coredb.CoreDB().getValue(cls.GENERAL_XPATH + '/timeTransient') == 'true'

    @classmethod
    def isCompressible(cls):
        return coredb.CoreDB().getValue(cls.GENERAL_XPATH + '/flowType') == 'compressible'

    @classmethod
    def setFlowType(cls, compressible: bool, db=None):
        if db is None:
            import warnings
            warnings.warn("setFlowType without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        val = 'compressible' if compressible else 'incompressible'
        db.setValue(cls.GENERAL_XPATH + '/flowType', val)

    @classmethod
    def setSolverAlgorithm(cls, algo: SolverAlgorithm, db=None):
        if db is None:
            import warnings
            warnings.warn("setSolverAlgorithm without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        try:
            previous = db.getValue(cls.GENERAL_XPATH + '/solverAlgorithm')
        except LookupError:
            previous = None
        db.setValue(cls.GENERAL_XPATH + '/solverAlgorithm', algo.value)
        density = SolverAlgorithm.DENSITY_BASED.value
        if (previous == density) != (algo.value == density):  # FA-A23-5: shockFluid scheme defaults
            from foamflow.coredb.numerical_db import applyShockFluidSchemeDefaults
            applyShockFluidSchemeDefaults(db, algo.value == density)

    @classmethod
    def setSolverWrapper(cls, wrapper: str, db=None):
        if db is None:
            import warnings
            warnings.warn("setSolverWrapper without explicit db is deprecated", DeprecationWarning, stacklevel=2)
            db = coredb.CoreDB()
        xpath = cls.GENERAL_XPATH + '/solverWrapper'
        if not db.exists(xpath):
            db.addElementFromString(cls.GENERAL_XPATH, '<solverWrapper xmlns="https://foamflow.org"/>')
        db.setValue(xpath, wrapper or '')

    @classmethod
    def getSolverWrapper(cls):
        db = coredb.CoreDB()
        xpath = cls.GENERAL_XPATH + '/solverWrapper'
        if not db.exists(xpath):
            return ''
        return db.getValue(xpath) or ''

    @classmethod
    def getSolverType(cls):
        return SolverType(coredb.CoreDB().getValue(cls.GENERAL_XPATH + '/solverType'))

    @classmethod
    def isPressureBased(cls):
        return cls.getSolverType() == SolverType.PRESSURE_BASED

    @classmethod
    def getSolverAlgorithm(cls):
        val = coredb.CoreDB().getValue(cls.GENERAL_XPATH + '/solverAlgorithm')
        if not val:
            return SolverAlgorithm.PRESSURE_BASED
        return SolverAlgorithm(val)

    @classmethod
    def isDensityBased(cls):
        return cls.getSolverAlgorithm() == SolverAlgorithm.DENSITY_BASED

#
#
# class ScalarObserver(IUserDefinedScalarObserver):
#     ABL_SCALARS_XPATH = GeneralDB.GENERAL_XPATH + '/atmosphericBoundaryLayer/userDefinedScalars'
#
#     def scalarAdded(self, db, scalarID):
#         ABLScalars = db.getElement(self.ABL_SCALARS_XPATH)
#
#         ABLScalars.append(xml.createElement('<scalar xmlns="https://foamflow.org">'
#                                             f'  <scalarID>{scalarID}</scalarID>'
#                                             '   <value>0</value>'
#                                             '</scalar>'))
#
#     def scalarRemoving(self, db, scalarID):
#         xml.removeElement(db.getElement(self.ABL_SCALARS_XPATH), f'scalar[scalarID="{scalarID}"]')
#
#     def scalarsCleared(self, db):
#         db.clearElement(self.ABL_SCALARS_XPATH)
#
#
# class MaterialObserver(IMaterialObserver):
#     ABL_SPECIES_XPATH = GeneralDB.GENERAL_XPATH + '/atmosphericBoundaryLayer/species'
#
#     def mixtureAdded(self, db, mid: str, species, primary):
#         mixture = xml.createElement(f'<mixture xmlns="https://foamflow.org"><mid>{mid}</mid></mixture>')
#         for sid in species:
#             mixture.append(xml.createElement(f'<specie xmlns="https://foamflow.org">'
#                                              f' <mid>{sid}</mid><value>{1 if sid == primary else 0}</value>'
#                                              f'</specie>'))
#
#         db.getElement(self.ABL_SPECIES_XPATH).append(mixture)
#
#     def mixtureRemoving(self, db, mid: str):
#         xml.removeElement(db.getElement(self.ABL_SPECIES_XPATH), f'mixture[mid="{mid}"]')
#
#     def specieAdded(self, db, mid: str, mixtureID):
#         mixture = db.getElements(f'{self.ABL_SPECIES_XPATH}/mixture[mid="{mixtureID}"]')
#         mixture.append(xml.createElement('<specie xmlns="https://foamflow.org">'
#                                          f' <mid>{mid}</mid><value>0</value>'
#                                          '</specie>'))
#
#     def specieRemoving(self, db, mid: str, primarySpecie):
#         specie = db.getElement(f'{self.ABL_SPECIES_XPATH}/mixture/specie[mid="{mid}"]')
#         mixture = specie.getparent()
#         mixture.remove(specie)
#
#         # allZero = True
#         for specie in xml.getElements(mixture, 'specie'):
#             self._removeSpecieInComposition(primarySpecie, specie)
#         #     allZero = allZero and (float(xml.getText(specie, 'value')) == 0)
#         #
#         # if allZero:
#         #     element = xml.getElement(mixture, f'specie[mid="{primarySpecie}"]')
#         #     xml.setText(element, 'value', '1')
