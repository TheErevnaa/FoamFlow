# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.base.material.material import MaterialType

class SpeciesThermo(DictionaryFile):
    """Writer for constant/speciesThermo in multicomponent and reacting cases."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'speciesThermo'
        )
        self._rname = rname
        self._db = CoreDBReader()

    def build(self):
        if self._data is not None:
            return self

        # Check if species transport is enabled
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        workflow = SpeciesCombustionModelDB.getWorkflowType()

        if params.get('enabled') or workflow in ('nonReactingMulticomponent', 'reactingMulticomponent', 'premixedXi'):
            mid = params.get('mixtureMaterial')
            if not mid:
                mid = RegionDB.getMaterial(self._rname)
        else:
            mid = RegionDB.getMaterial(self._rname)

        if MaterialDB.getType(mid) != MaterialType.MIXTURE:
            return self

        from foamflow.openfoam.constant.thermophysical_properties import (
            _mixtureThermodynamics, _mixtureTransport, _mixtureSpecie, _mixtureEquationOfState, elementsEntry,
            SpecificHeatSpecification, TransportSpecification, DensitySpecification, TurbulenceModelsDB
        )
        
        path = MaterialDB.getXPath(mid)
        tModel = TurbulenceModelsDB.getModel()
        transportSpec = TransportSpecification(self._db.getValue(path + '/transport/specification'))
        specificHeatSpec = SpecificHeatSpecification(self._db.getValue(path + '/specificHeat/specification'))
        densitySpec = DensitySpecification(self._db.getValue(path + '/density/specification'))

        self._data = {}
        for specie, name in MaterialDB.getSpecies(mid).items():
            spath = MaterialDB.getXPath(specie)
            self._data[name] = {
                'thermodynamics': _mixtureThermodynamics(specificHeatSpec, self._db, spath, caseEnergy(self._db, path), densitySpec),  # ML-6.8
                'transport': _mixtureTransport(tModel, transportSpec, self._db, spath),
                'specie': _mixtureSpecie(self._db, spath), **elementsEntry(self._db, spath)  # GG-173/GG-329
            }
            if eos := _mixtureEquationOfState(densitySpec, self._db, spath):
                self._data[name]['equationOfState'] = eos
            # DF-21 (GW.6 lane A, owner yes 2026-12-07): no per-specie transport.Dm; v13 reads Dm only in Fickian (Fickian.C:172-193)

        return self


def caseEnergy(db, path) -> str:
    """ML-6.8: the energy form the region's physicalProperties uses for this mixture.

    speciesThermo carries the same specie blocks as physicalProperties, so it must
    use the same Cp/Cv keying. _constructFluid sets thermoType/energy from the
    material's stored selection, else sensibleInternalEnergy for a density-based
    solver, else sensibleEnthalpy (thermophysical_properties.py, the `thermo_energy`
    default and the `if energy:` block), and builds every specie's thermodynamics
    with it; this mirrors that rule for a single-region (energy not caller-forced)
    multicomponent case. Before, speciesThermo always wrote sensibleEnthalpy (Cp).
    """
    from foamflow.coredb.general_db import GeneralDB
    xp = path + '/thermoType/energy'
    if db.exists(xp):  # stored, even empty (then _constructFluid's default)
        return (db.getValue(xp) or '').strip() or 'sensibleEnthalpy'
    if db.getValue(GeneralDB.GENERAL_XPATH + '/solverAlgorithm') == 'density_based':
        return 'sensibleInternalEnergy'
    return 'sensibleEnthalpy'
