#!/usr/bin/env python
# -*- coding: utf-8 -*-

from itertools import combinations
from typing import Optional

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.base.material.material import DensitySpecification, TransportSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB, CavitationModel
from foamflow.openfoam.file_system import FileSystem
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

        if not ModelsDB.isMultiphaseModelOn():
            if not ModelsDB.isEnergyModelOn():
                mid = RegionDB.getMaterial(self._rname)
                density = self._db.getDensity([(mid, 1)], 0, 0)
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
        solver = findSolver()
        if hasattr(solver, 'physics_family'):
            family = solver.physics_family
            if family in ('vof_two_phase', 'vof_multiphase', 'vof_cavitation'):
                return self  # PhaseProperties handles v13 VoF

        return self

        self._data = {}

        mid = RegionDB.getMaterial(self._rname)
        dSpec = DensitySpecification(self._db.getValue(f'{MaterialDB.getXPath(mid)}/density/specification'))
        tSpec = TransportSpecification(self._db.getValue(f'{MaterialDB.getXPath(mid)}/transport/specification'))
        if dSpec == DensitySpecification.CONSTANT and tSpec == TransportSpecification.CONSTANT:
            self._data['transportModel'] = 'Newtonian'

            density = float(self._db.getValue(f'{MaterialDB.getXPath(mid)}/density/constant'))
            viscosity = float(self._db.getValue(f'{MaterialDB.getXPath(mid)}/transport/viscosity'))

            nu = viscosity / density
            self._data['nu'] = f'[ 0 2 -1 0 0 0 0 ] {nu}'

        self._data['rhoInf'] = 1.2

        return self

    def _buildForInterFoam(self) -> Optional[dict]:
        materials = RegionDB.getSecondaryMaterials(self._rname)
        if len(materials) == 0:  # It is not MULTI-phase
            return None

        # * "interFoam" supports only one secondary material
        # * primary material should go last
        materials = [materials[0], RegionDB.getMaterial(self._rname)]

        phases = []
        data = {
            'phases': phases,
        }

        for mid in materials:
            name = MaterialDB.getOpenfoamName(mid)
            phases.append(name)
            data[name] = self._buildMaterial(mid)

        tensions = dict([((mid1, mid2), tension) for mid1, mid2, tension in self._db.getSurfaceTensions(self._rname)])
        if (materials[0], materials[1]) in tensions:
            t = tensions[(materials[0], materials[1])]
        elif (materials[1], materials[0]) in tensions:
            t = tensions[(materials[1], materials[0])]
        else:
            t = 0

        data['sigma'] = t

        return data

    def _buildForMultiphaseInterFoam(self) -> Optional[dict]:
        materials = RegionDB.getSecondaryMaterials(self._rname)
        if len(materials) == 0:  # It is not MULTI-phase
            return None

        # primary material may locate at first.
        # "nAlphaSubCycles" seems to treat the first material as reference
        mid = RegionDB.getMaterial(self._rname)
        materials.insert(0, mid)

        phases = []

        for mid in materials:
            name = MaterialDB.getOpenfoamName(mid)
            phases.append((name, self._buildMaterial(mid)))

        sigmas = []

        tensions = dict([((mid1, mid2), tension) for mid1, mid2, tension in self._db.getSurfaceTensions(self._rname)])

        for mid1, mid2 in combinations(materials, 2):
            if (mid1, mid2) in tensions:
                t = tensions[(mid1, mid2)]
            elif (mid2, mid1) in tensions:
                t = tensions[(mid2, mid1)]
            else:
                t = 0

            sigmas.append(([MaterialDB.getOpenfoamName(mid1), MaterialDB.getOpenfoamName(mid2)], t))

        data = {
            'phases': phases,
            'sigmas': sigmas
        }

        return data

    def _buildForInterPhaseChangeFoam(self) -> Optional[dict]:
        materials = RegionDB.getSecondaryMaterials(self._rname)
        if len(materials) != 1:
            return None

        # * "interFoam" supports only one secondary material
        # * primary material should go last
        materials = [materials[0], RegionDB.getMaterial(self._rname)]

        cavitationXPath = RegionDB.getXPath(self._rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]/cavitation'
        cavitationModel = CavitationModel(self._db.getValue(cavitationXPath + '/model'))

        tensions = dict([((mid1, mid2), tension) for mid1, mid2, tension in self._db.getSurfaceTensions(self._rname)])
        if (materials[0], materials[1]) in tensions:
            t = tensions[(materials[0], materials[1])]
        elif (materials[1], materials[0]) in tensions:
            t = tensions[(materials[1], materials[0])]
        else:
            t = 0

        phases = []
        data = {
            'phases': phases,
            'pSat': self._db.getValue(cavitationXPath + '/vaporizationPressure'),
            'sigma': t
        }

        for mid in materials:
            name = MaterialDB.getOpenfoamName(mid)
            phases.append(name)
            data[name] = self._buildMaterial(mid)

        constantsXPath = f'{cavitationXPath}/{cavitationModel.value}'
        if cavitationModel == CavitationModel.SCHNERR_SAUER:
            data['phaseChangeTwoPhaseMixture'] ='SchnerrSauer'
            data['SchnerrSauerCoeffs'] = {
                'n':self._db.getValue(constantsXPath + '/bubbleNumberDensity'),
                'dNuc': self._db.getValue(constantsXPath + '/bubbleDiameter'),
                'Cc': self._db.getValue(constantsXPath + '/evaporationCoefficient'),
                'Cv': self._db.getValue(constantsXPath + '/condensationCoefficient')
            }
        elif cavitationModel == CavitationModel.KUNZ:
            data['phaseChangeTwoPhaseMixture'] ='Kunz'
            data['KunzCoeffs'] = {
                'UInf':self._db.getValue(constantsXPath + '/freeStreamVelocity'),
                'tInf': self._db.getValue(constantsXPath + '/meanFlowTimeScale'),
                'Cc': self._db.getValue(constantsXPath + '/evaporationCoefficient'),
                'Cv': self._db.getValue(constantsXPath + '/condensationCoefficient')
            }
        elif cavitationModel == CavitationModel.MERKLE:
            data['phaseChangeTwoPhaseMixture'] ='Merkle'
            data['MerkleCoeffs'] = {
                'UInf':self._db.getValue(constantsXPath + '/freeStreamVelocity'),
                'tInf': self._db.getValue(constantsXPath + '/meanFlowTimeScale'),
                'Cc': self._db.getValue(constantsXPath + '/evaporationCoefficient'),
                'Cv': self._db.getValue(constantsXPath + '/condensationCoefficient')
            }

        return data

    def _buildMaterial(self, mid):
        xpath = MaterialDB.getXPath(mid)

        density = self._db.getDensity([(mid, 1)], 0, 0)
        transportSpec = TransportSpecification(self._db.getValue(xpath + '/transport/specification'))

        if transportSpec == TransportSpecification.CROSS_POWER_LAW:
            return {
                'transportModel': 'CrossPowerLaw',
                'CrossPowerLawCoeffs': {
                    'nu0': self._db.getValue(xpath + '/transport/cross/zeroShearViscosity'),
                    'nuInf': self._db.getValue(xpath + '/transport/cross/infiniteShearViscosity'),
                    'm': self._db.getValue(xpath + '/transport/cross/naturalTime'),
                    'n': self._db.getValue(xpath + '/transport/cross/powerLawIndex')
                },
                'rho': density
            }

        elif transportSpec == TransportSpecification.HERSCHEL_BULKLEY:
            return {
                'transportModel': 'HerschelBulkley',
                'HerschelBulkleyCoeffs': {
                    'nu0': self._db.getValue(xpath + '/transport/herschelBulkley/zeroShearViscosity'),
                    'tau0': self._db.getValue(xpath + '/transport/herschelBulkley/yieldStressThreshold'),
                    'k': self._db.getValue(xpath + '/transport/herschelBulkley/consistencyIndex'),
                    'n': self._db.getValue(xpath + '/transport/herschelBulkley/powerLawIndex')
                },
                'rho': density
            }

        elif transportSpec == TransportSpecification.BIRD_CARREAU:
            return {
                'transportModel': 'BirdCarreau',
                'BirdCarreauCoeffs': {
                    'nu0': self._db.getValue(xpath + '/transport/carreau/zeroShearViscosity'),
                    'nuInf': self._db.getValue(xpath + '/transport/carreau/infiniteShearViscosity'),
                    'k': self._db.getValue(xpath + '/transport/carreau/relaxationTime'),
                    'n': self._db.getValue(xpath + '/transport/carreau/powerLawIndex'),
                    'a': self._db.getValue(xpath + '/transport/carreau/linearityDeviation')
                },
                'rho': density
            }

        elif transportSpec == TransportSpecification.POWER_LAW:
            return {
                'transportModel': 'powerLaw',
                'powerLawCoeffs': {
                    'nuMax': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/maximumViscosity'),
                    'nuMin': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/minimumViscosity'),
                    'k': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/consistencyIndex'),
                    'n': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/powerLawIndex')
                },
                'rho': density
            }

        viscosity = self._db.getViscosity([(mid, 1)], 0)
        if density > 0:
            nu = viscosity / density
        else:  # To prevent device-by-zero exception. Some configurations may be inconsistent.
            nu = viscosity

        return {
            'transportModel': 'Newtonian',
            'nu': nu,
            'rho': density
        }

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
