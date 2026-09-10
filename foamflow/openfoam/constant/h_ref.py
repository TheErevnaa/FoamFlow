#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v13 writer for constant/hRef.

OpenFOAM 13 buoyant fluid solvers that use the hydrostatic pressure split
(p_rgh / ph_rgh) read a reference height from a uniformDimensionedScalarField
file constant/hRef, e.g.:

    dimensions      [0 1 0 0 0 0 0];
    value           1;

hRef is the height at which p_rgh == p; the solver forms gh = (g & (h - hRef)).
It is a modelling choice (not gravity-derivable), so the value is sourced from
the operating conditions: GeneralDB.OPERATING_CONDITIONS_XPATH + '/referenceHeight'
(distinct from the atmosphericBoundaryLayer referenceHeight).

The writer is only registered by the adapters when the region uses a buoyant
pressure mode (see CaseSpec.buoyant_pressure_mode / solver.usePrgh), so plain-p
cases never emit it — matching the tutorials (smallPoolFire ships hRef; the
plain-p verticalChannel does not).
"""
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.openfoam.file_system import FileSystem


class HRef(DictionaryFile):
    DIMENSIONS = '[0 1 0 0 0 0 0]'

    def __init__(self, region: str = ''):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(region), 'hRef')

    def build(self):
        if self._data is not None:
            return self

        db = CoreDBReader()
        try:
            height = float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/referenceHeight'))
        except (LookupError, ValueError, TypeError):
            height = 0.0

        self._data = {
            'dimensions': self.DIMENSIONS,
            'value': height,
        }

        return self
