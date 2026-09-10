#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.structural_db import StructuralDB


class MechanicalProperties(DictionaryFile):
    """constant/mechanicalProperties for solidDisplacement.
    
    Defines elastic material properties:
      - rho (density)
      - E (Young's modulus)
      - nu (Poisson's ratio)
      - planeStress (yes/no for 2D problems)
    """
    
    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(rname),
                         'mechanicalProperties')
        self._rname = rname
        self._db = CoreDBReader()
    
    def build(self):
        if self._data is not None:
            return self
        
        mid = RegionDB.getMaterial(self._rname)
        xpath = MaterialDB.getXPath(mid)
        
        # Read mechanical properties from material
        # Provide defaults if not found in db
        youngs_modulus = self._db.getValue(xpath + '/mechanical/youngsModulus') or '2e11'
        poissons_ratio = self._db.getValue(xpath + '/mechanical/poissonsRatio') or '0.3'
        density = self._db.getValue(xpath + '/density/constant') or '7850'
        
        self._data = {
            'rho': f'rho [1 -3 0 0 0 0 0] {density}',
            'nu': f'nu [0 0 0 0 0 0 0] {poissons_ratio}',
            'E': f'E [1 -1 -2 0 0 0 0] {youngs_modulus}',
            'planeStress': 'yes' if StructuralDB.isPlaneStress() else 'no',
        }
        
        return self
