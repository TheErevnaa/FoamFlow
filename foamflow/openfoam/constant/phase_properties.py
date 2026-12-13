#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Generates constant/phaseProperties for OpenFOAM v13 VoF cases.
Replaces the VOF-specific branches in transport_properties.py.
"""

from itertools import combinations
from typing import Optional

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.base.material.material import TransportSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB, CavitationModel
from foamflow.coredb.surface_tension_db import SurfaceTensionDB
from foamflow.openfoam.file_system import FileSystem; from foamflow.openfoam.v13.region_module import region_solves_energy as _region_solves_energy


class PhaseProperties(DictionaryFile):
    """Writer for constant/phaseProperties in OpenFOAM v13 VoF cases."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'phaseProperties'
        )
        self._rname = rname
        self._db = CoreDBReader()

    def build(self):
        if self._data is not None:
            return self

        secondaries = RegionDB.getSecondaryMaterials(self._rname)
        if len(secondaries) == 0:
            return self  # Not a multiphase case

        primary_mid = RegionDB.getMaterial(self._rname)
        numPhases = len(secondaries) + 1

        if numPhases > 2:
            self._data = self._buildMultiphase(primary_mid, secondaries)
        else:
            self._data = self._buildTwoPhase(primary_mid, secondaries[0])

        return self

    def _buildTwoPhase(self, primary_mid: str, secondary_mid: str) -> dict:
        """Build phaseProperties for 2-phase VoF (with or without cavitation)."""
        # v13: secondary material listed first, primary last
        materials = [secondary_mid, primary_mid]
        phase_names = [MaterialDB.getOpenfoamName(mid) for mid in materials]

        data = {
            'phases': phase_names,
        }

        # Phase sub-dictionaries
        for mid in materials:
            name = MaterialDB.getOpenfoamName(mid)
            data[name] = self._buildPhaseEntry(mid)

        # Surface tension
        data['sigma'] = self._buildSurfaceTension(primary_mid, secondary_mid)

        # FA-RC-4: no massTransfer block here. In OpenFOAM 13 cavitation and mass
        # transfer are fvModels read from constant/fvModels (massTransfer.H:155
        # TypeName("massTransfer"), VoFCavitation); nothing looks up
        # phaseProperties/massTransfer, so the settings go to the fvModel only.

        return data

    def _buildMultiphase(self, primary_mid: str, secondaries: list[str]) -> dict:
        """Build phaseProperties for N-phase (>2) VoF."""
        all_mids = [primary_mid] + list(secondaries)
        phase_names = [MaterialDB.getOpenfoamName(mid) for mid in all_mids]

        data = {
            'phases': phase_names,
        }

        for mid in all_mids:
            name = MaterialDB.getOpenfoamName(mid)
            data[name] = self._buildPhaseEntry(mid)

        # Surface tension pairs. incompressibleMultiphaseVoF (>2 phases) reads
        # `sigmas ( (a b) <scalar> ... )` — a bare scalar per pair, NOT the
        # two-phase `sigma { type constant; sigma X; }` dict. Emitting the dict
        # made the solver fatal "wrong token type - expected Scalar, found '{'"
        # (damBreak4phase). Use the scalar surface-tension value here.
        sigmas = []
        for mid1, mid2 in combinations(all_mids, 2):
            sigmas.append((
                [MaterialDB.getOpenfoamName(mid1), MaterialDB.getOpenfoamName(mid2)],
                self._surfaceTensionScalar(mid1, mid2)
            ))

        data['sigmas'] = sigmas
        return data

    def _surfaceTensionScalar(self, mid1: str, mid2: str) -> float:
        """Scalar surface tension for a pair (multiphase `sigmas` list form).

        Prefers a configured constant surface-tension model's sigma value, else
        the raw pairwise value from the surface-tension table."""
        model = self._buildSurfaceTension(mid1, mid2)
        if isinstance(model, dict):
            val = model.get('sigma')
            if val is not None:
                try:
                    return float(val)
                except (TypeError, ValueError):
                    return self._droppedSigmaModel(model, mid1, mid2)
            return self._droppedSigmaModel(model, mid1, mid2)
        return model

    def _buildPhaseEntry(self, mid: str) -> dict:
        """Build per-phase transport sub-dictionary."""
        xpath = MaterialDB.getXPath(mid)
        from foamflow.openfoam.constant.phase_physical_properties import case_density
        density = case_density(self._db, self._rname, mid)  # WB-070: not T = 0
        tSpec = TransportSpecification(
            self._db.getValue(xpath + '/transport/specification')
        )

        if tSpec == TransportSpecification.CROSS_POWER_LAW:
            entry = {
                'transportModel': 'CrossPowerLaw',
                'CrossPowerLawCoeffs': {
                    'nu0': self._db.getValue(xpath + '/transport/cross/zeroShearViscosity'),
                    'nuInf': self._db.getValue(xpath + '/transport/cross/infiniteShearViscosity'),
                    'm': self._db.getValue(xpath + '/transport/cross/naturalTime'),
                    'n': self._db.getValue(xpath + '/transport/cross/powerLawIndex'),
                },
            }
        elif tSpec == TransportSpecification.HERSCHEL_BULKLEY:
            entry = {
                'transportModel': 'HerschelBulkley',
                'HerschelBulkleyCoeffs': {
                    'nu0': self._db.getValue(xpath + '/transport/herschelBulkley/zeroShearViscosity'),
                    'tau0': self._db.getValue(xpath + '/transport/herschelBulkley/yieldStressThreshold'),
                    'k': self._db.getValue(xpath + '/transport/herschelBulkley/consistencyIndex'),
                    'n': self._db.getValue(xpath + '/transport/herschelBulkley/powerLawIndex'),
                },
            }
        elif tSpec == TransportSpecification.BIRD_CARREAU:
            entry = {
                'transportModel': 'BirdCarreau',
                'BirdCarreauCoeffs': {
                    'nu0': self._db.getValue(xpath + '/transport/carreau/zeroShearViscosity'),
                    'nuInf': self._db.getValue(xpath + '/transport/carreau/infiniteShearViscosity'),
                    'k': self._db.getValue(xpath + '/transport/carreau/relaxationTime'),
                    'n': self._db.getValue(xpath + '/transport/carreau/powerLawIndex'),
                    'a': self._db.getValue(xpath + '/transport/carreau/linearityDeviation'),
                },
            }
        elif tSpec == TransportSpecification.POWER_LAW:
            entry = {
                'transportModel': 'powerLaw',
                'powerLawCoeffs': {
                    'nuMax': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/maximumViscosity'),
                    'nuMin': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/minimumViscosity'),
                    'k': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/consistencyIndex'),
                    'n': self._db.getValue(xpath + '/transport/nonNewtonianPowerLaw/powerLawIndex'),
                },
            }
        else:
            # Newtonian
            viscosity = self._db.getViscosity([(mid, 1)], 0)
            nu = viscosity / density if density > 0 else viscosity
            entry = {
                'transportModel': 'Newtonian',
                'nu': nu,
            }

        entry['rho'] = density
        return entry

    def _getSurfaceTension(self, mid1: str, mid2: str) -> float:
        """Get surface tension between two materials."""
        tensions = dict([
            ((m1, m2), t)
            for m1, m2, t in self._db.getSurfaceTensions(self._rname)
        ])
        return tensions.get((mid1, mid2),
                            tensions.get((mid2, mid1), 0))

    def _buildSurfaceTension(self, mid1: str, mid2: str):
        """Build the OpenFOAM v13 sigma model for a material pair."""
        for a, b in ((mid1, mid2), (mid2, mid1)):
            if SurfaceTensionDB.hasModel(self._rname, a, b, self._db):
                model = SurfaceTensionDB.buildOpenFoamModel(self._rname, a, b, self._db)
                # FA-RC-7: temperatureDependent looks up T
                # (temperatureDependentSurfaceTension.C:87); with energy off
                # there is no T, so a stored one writes as constant.
                if (isinstance(model, dict) and model.get('type') == 'temperatureDependent'
                        and not _region_solves_energy(self._rname)):  # MRMP: the region's module
                    return {'type': 'constant',
                            'sigma': SurfaceTensionDB.getConstant(self._rname, a, b, self._db)}
                return model
        return self._getSurfaceTension(mid1, mid2)

    def _buildCavitation(self) -> Optional[dict]:
        """Build v13 cavitation/mass-transfer entries if configured."""
        cavXpath = (
            RegionDB.getXPath(self._rname)
            + '/phaseInteractions/massTransfers'
            + '/massTransfer[mechanism="cavitation"]/cavitation'
        )
        if not self._db.exists(cavXpath + '/model'):
            return None
        model = CavitationModel(self._db.getValue(cavXpath + '/model'))
        if model == CavitationModel.NONE:
            return None

        return self._buildCavitationDict(model, cavXpath)

    def _buildCavitationDict(
        self, model: CavitationModel, xpath: str
    ) -> dict:
        """Build the v13 massTransfer sub-dictionary for cavitation."""
        constantsXPath = f'{xpath}/{model.value}'

        result = {
            'massTransfer': {
                'pSat': self._db.getValue(xpath + '/vaporizationPressure'),
            }
        }

        mt = result['massTransfer']

        if model == CavitationModel.SCHNERR_SAUER:
            mt['model'] = 'SchnerrSauer'
            mt['SchnerrSauerCoeffs'] = {
                'n': self._db.getValue(constantsXPath + '/bubbleNumberDensity'),
                'dNuc': self._db.getValue(constantsXPath + '/bubbleDiameter'),
                'Cc': self._db.getValue(constantsXPath + '/condensationCoefficient'),
                'Cv': self._db.getValue(constantsXPath + '/evaporationCoefficient'),
            }
        elif model == CavitationModel.KUNZ:
            mt['model'] = 'Kunz'
            mt['KunzCoeffs'] = {
                'UInf': self._db.getValue(constantsXPath + '/freeStreamVelocity'),
                'tInf': self._db.getValue(constantsXPath + '/meanFlowTimeScale'),
                'Cc': self._db.getValue(constantsXPath + '/condensationCoefficient'),
                'Cv': self._db.getValue(constantsXPath + '/evaporationCoefficient'),
            }
        elif model == CavitationModel.MERKLE:
            mt['model'] = 'Merkle'
            mt['MerkleCoeffs'] = {
                'UInf': self._db.getValue(constantsXPath + '/freeStreamVelocity'),
                'tInf': self._db.getValue(constantsXPath + '/meanFlowTimeScale'),
                'Cc': self._db.getValue(constantsXPath + '/condensationCoefficient'),
                'Cv': self._db.getValue(constantsXPath + '/evaporationCoefficient'),
            }
        elif model == CavitationModel.SAITO:
            # Saito.C:44-47 reads Ca, Cv, Cc and alphaNuc unconditionally, so all
            # four are always written -- omitting any one is a FatalIOError, not
            # a defaulted value. This model lives in
            # libcompressibleCavitationModels.so, so the dialog offers it for a
            # compressible VoF solver and for multiphaseEuler, which links it (FF-0768).
            mt['model'] = 'Saito'

            def _saito(leaf, default):
                # <saito> is minOccurs=0 (making it required broke loading for
                # every pre-v53 project), so a document the migration has not
                # touched may not carry it. getValue would raise and abort the
                # whole dictionary build.
                path = f'{constantsXPath}/{leaf}'
                try:
                    return self._db.getValue(path) if self._db.exists(path) else default
                except (LookupError, ValueError, TypeError):
                    return default

            mt['SaitoCoeffs'] = {
                'Ca': _saito('Ca', '0.1'),
                'Cv': _saito('Cv', '1'),
                'Cc': _saito('Cc', '1'),
                'alphaNuc': _saito('alphaNuc', '1e-3'),
            }

        return result

    # ------------------------------------------------------------ FF-0135
    # Appended after every line the defect register cites in this file, so
    # the fix moves none of those addresses.

    def _droppedSigmaModel(self, model: dict, mid1: str, mid2: str) -> float:
        """FF-0135. The pair's model cannot be written as one number.

        The n-phase `sigmas` list holds one bare scalar per pair; every
        n-phase VoF tutorial in v13 writes it that way, and the two-phase
        `sigma { type ...; }` dict here is the damBreak4phase fatal. So the
        table value is still what gets written. What changed is that a
        model other than `constant` is no longer dropped in silence: the
        warning names the model, the pair and the number written instead.
        """
        value = self._getSurfaceTension(mid1, mid2)
        kind = model.get('type', 'constant')
        if kind != 'constant':
            import logging
            logging.getLogger(__name__).warning(
                'phaseProperties: the %s surface-tension model of pair '
                '(%s, %s) cannot be written into the n-phase sigmas list, '
                'which holds one number per pair; the table value %s is '
                'written instead and the model is dropped.',
                kind, mid1, mid2, value)
        return value
