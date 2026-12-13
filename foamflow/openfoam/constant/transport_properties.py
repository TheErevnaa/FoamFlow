#!/usr/bin/env python
# -*- coding: utf-8 -*-

from itertools import combinations
from typing import Optional

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.base.material.material import DensitySpecification, TransportSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB, CavitationModel
from foamflow.openfoam.file_system import FileSystem; from foamflow.openfoam.constant.case_density import case_density
from foamflow.openfoam.solver import findSolver


class TransportProperties(DictionaryFile):
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname), 'transportProperties')

        self._rname = rname
        self._db = CoreDBReader()

    def build(self):
        if self._data is not None:
            return self

        from foamflow.coredb.models_db import ModelsDB

        if not RegionDB.isMultiphaseRegion(self._rname):  # MRMP: the region's own model
            if not ModelsDB.isEnergyModelOn():
                mid = RegionDB.getMaterial(self._rname)
                density = case_density(self._db, self._rname, mid)  # WB-070: not T = 0 K
                viscosity = self._db.getViscosity([(mid, 1)], 0)
                nu = viscosity / density if density > 0 else viscosity

                tSpec = TransportSpecification(
                    self._db.getValue(f'{MaterialDB.getXPath(mid)}/transport/specification'))

                if tSpec == TransportSpecification.CONSTANT:
                    self._data = {
                        'transportModel': 'Newtonian',
                        'nu': f'[0 2 -1 0 0 0 0] {nu}'
                    }
                else:
                    self._data = self._buildNonNewtonian(mid)
                return self
            else:
                return self

        # v13 VoF uses PhaseProperties, not TransportProperties
        solver = findSolver(self._rname)  # MRMP: the region's module
        if hasattr(solver, 'physics_family'):
            family = solver.physics_family
            if family in ('vof_two_phase', 'vof_multiphase', 'vof_cavitation'):
                return self  # PhaseProperties handles v13 VoF

        return self

    def _buildNonNewtonian(self, mid) -> dict:
        xpath = MaterialDB.getXPath(mid)
        tSpec = TransportSpecification(self._db.getValue(xpath + '/transport/specification'))
        
        if tSpec == TransportSpecification.CROSS_POWER_LAW:
            return {
                'transportModel': 'CrossPowerLaw',
                'CrossPowerLawCoeffs': {
                    'nu0': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/zeroShearViscosity")}',
                    'nuInf': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/infiniteShearViscosity")}',
                    'm': f'[0 0 1 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/naturalTime")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/cross/powerLawIndex")}'
                }
            }
        elif tSpec == TransportSpecification.HERSCHEL_BULKLEY:
            return {
                'transportModel': 'HerschelBulkley',
                'HerschelBulkleyCoeffs': {
                    'nu0': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/zeroShearViscosity")}',
                    'tau0': f'[0 2 -2 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/yieldStressThreshold")}',
                    'k': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/consistencyIndex")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/herschelBulkley/powerLawIndex")}'
                }
            }
        elif tSpec == TransportSpecification.BIRD_CARREAU:
            return {
                'transportModel': 'BirdCarreau',
                'BirdCarreauCoeffs': {
                    'nu0': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/zeroShearViscosity")}',
                    'nuInf': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/infiniteShearViscosity")}',
                    'k': f'[0 0 1 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/relaxationTime")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/powerLawIndex")}',
                    'a': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/carreau/linearityDeviation")}'
                }
            }
        elif tSpec == TransportSpecification.POWER_LAW:
            return {
                'transportModel': 'powerLaw',
                'powerLawCoeffs': {
                    'nuMax': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/maximumViscosity")}',
                    'nuMin': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/minimumViscosity")}',
                    'k': f'[0 2 -1 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/consistencyIndex")}',
                    'n': f'[0 0 0 0 0 0 0] {self._db.getValue(xpath + "/transport/nonNewtonianPowerLaw/powerLawIndex")}'
                }
            }
        import logging
        logging.getLogger(__name__).warning(
            f'Unknown transport specification for material at {xpath}. '
            f'No transportProperties content generated.')
        return {'transportModel': 'Newtonian', 'nu': '[0 2 -1 0 0 0 0] 0'}
