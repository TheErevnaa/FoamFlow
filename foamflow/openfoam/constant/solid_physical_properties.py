# -*- coding: utf-8 -*-
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

class SolidPhysicalProperties(DictionaryFile):
    """constant/physicalProperties for solid and solidDisplacement in v13."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'physicalProperties'
        )
        self._rname = rname
        self._db = CoreDBReader()

    def build(self):
        if self._data is not None:
            return self

        from foamflow.openfoam.solver import is_structural_solid
        if not is_structural_solid():
            from foamflow.openfoam.constant.thermophysical_properties import _constructSolid
            self._data = _constructSolid(self._rname)
            return self

        mid = RegionDB.getMaterial(self._rname)
        xpath = MaterialDB.getXPath(mid)

        # Retrieve values with standard defaults
        density = self._db.getValue(xpath + '/density/constant') or '7850'
        youngs_modulus = self._db.getValue(xpath + '/mechanical/youngsModulus') or '2e11'
        poissons_ratio = self._db.getValue(xpath + '/mechanical/poissonsRatio') or '0.3'
        conductivity = self._db.getValue(xpath + '/thermal/conductivity') or '60.5'
        specific_heat = self._db.getValue(xpath + '/thermal/specificHeat') or '434'
        thermal_expansion = self._db.getValue(xpath + '/thermal/thermalExpansionCoeff') or '1.1e-05'

        # Write OpenFOAM v13 solid properties format (sub-dictionaries)
        self._data = {
            'rho': {
                'type': 'uniform',
                'value': f'[1 -3 0 0 0 0 0] {density}'
            },
            'E': {
                'type': 'uniform',
                'value': f'[1 -1 -2 0 0 0 0] {youngs_modulus}'
            },
            'nu': {
                'type': 'uniform',
                'value': f'[0 0 0 0 0 0 0] {poissons_ratio}'
            },
            'kappa': {
                'type': 'uniform',
                'value': f'[1 1 -3 -1 0 0 0] {conductivity}'
            },
            'Cv': {
                'type': 'uniform',
                'value': f'[0 2 -2 -1 0 0 0] {specific_heat}'
            },
            'alphav': {
                'type': 'uniform',
                'value': f'[0 0 0 -1 0 0 0] {thermal_expansion}'
            }
        }

        from foamflow.coredb.structural_db import StructuralDB
        self._data['planeStress'] = 'yes' if StructuralDB.isPlaneStress() else 'no'
        self._data['thermalStress'] = 'yes' if StructuralDB.isThermalStressEnabled() else 'no'

        return self
