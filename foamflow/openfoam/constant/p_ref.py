#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
G-05 fix: v13 writer for constant/pRef.

OpenFOAM 13 buoyant 'fluid' cases read the reference pressure from a
uniformDimensionedScalarField file constant/pRef, e.g.:

    dimensions      [1 -1 -2 0 0 0 0];
    value           1e5;

The only previous pRef writer lived in thermophysical_properties.py
(legacy backend; 'thermophysicalProperties' is a forbidden file under the
v13 adapters), so v13 buoyant cases had no pRef at all.

The value is the operating (absolute reference) pressure from
GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure' — the same source the
pressure boundary writer (p.py) uses for its gauge->absolute offset, which
keeps p, p_rgh and pRef mutually consistent.
"""
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.openfoam.file_system import FileSystem


class PRef(DictionaryFile):
    DIMENSIONS = '[1 -1 -2 0 0 0 0]'

    def __init__(self, region: str = ''):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(region), 'pRef')

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()
        try:
            pressure = float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        except (LookupError, ValueError, TypeError):
            pressure = 101325.0

        self._data = {
            'dimensions': self.DIMENSIONS,
            'value': pressure,
        }

        return self
