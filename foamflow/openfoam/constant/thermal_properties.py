#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.structural_db import StructuralDB


class ThermalProperties(DictionaryFile):
    """constant/thermalProperties for solidDisplacement.
    
    Controls thermal stress calculation:
      - thermalStress (yes/no toggle)
      - C (specific heat capacity)
      - k (thermal conductivity)
      - alpha (coefficient of thermal expansion)
      - T0 (reference temperature)
    """
    
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(rname),
                         'thermalProperties')
        self._rname = rname
        self._db = CoreDBReader()
    
    def build(self):
        if self._data is not None:
            return self
        
        thermal_stress = StructuralDB.isThermalStressEnabled()
        
        self._data = {
            'thermalStress': 'yes' if thermal_stress else 'no',
        }
        
        if thermal_stress:
            mid = RegionDB.getMaterial(self._rname)
            xpath = MaterialDB.getXPath(mid)
            
            specific_heat = self._db.getValue(xpath + '/thermal/specificHeat') or '434'
            conductivity = self._db.getValue(xpath + '/thermal/conductivity') or '60.5'
            thermal_expansion = self._db.getValue(xpath + '/thermal/thermalExpansionCoeff') or '1.1e-05'
            reference_temp = self._db.getValue(xpath + '/thermal/referenceTemperature') or '300'
            
            self._data['C'] = f'C [0 2 -2 -1 0 0 0] {specific_heat}'
            self._data['k'] = f'k [1 1 -3 -1 0 0 0] {conductivity}'
            self._data['alpha'] = f'alpha [0 0 0 -1 0 0 0] {thermal_expansion}'
            self._data['T0'] = f'T0 [0 0 0 1 0 0 0] {reference_temp}'
        
        return self
