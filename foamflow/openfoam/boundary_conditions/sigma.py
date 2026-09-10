#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""sigma.<phase> — viscoelastic extra-stress field (volSymmTensorField).

Solved by the Maxwell / Giesekus laminar stress models. Generic boundary
treatment: walls -> zeroGradient, open/outlet patches -> inletOutlet, and
constraint patches (empty/symmetry/cyclic/wedge) handled by the base class.
"""
from foamflow.coredb.boundary_db import BoundaryType
from foamflow.coredb.material_db import MaterialDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


class Sigma(BoundaryCondition):
    DIMENSIONS = '[0 2 -2 0 0 0 0]'
    ZERO = '(0 0 0 0 0 0)'

    # Open / outflow-type patches where the stress is convected out.
    _INLET_OUTLET_TYPES = {
        BoundaryType.PRESSURE_OUTLET.value,
        BoundaryType.OUTFLOW.value,
        BoundaryType.OPEN_CHANNEL_OUTLET.value,
        BoundaryType.FREE_STREAM.value,
    }

    def __init__(self, region, time, processorNo, mid: str):
        super().__init__(region, time, processorNo,
                         'sigma.' + MaterialDB.getOpenfoamName(mid),
                         DataClass.CLASS_VOL_SYMM_TENSOR_FIELD)
        self._mid = mid
        self._initialValue = self.ZERO

    def build0(self):
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if type_ in self._INLET_OUTLET_TYPES:
                field[name] = self._constructInletOutlet(self.ZERO)
            elif type_ in (BoundaryType.SYMMETRY.value,
                           BoundaryType.CYCLIC.value,
                           BoundaryType.CYCLIC_ACMI.value,
                           BoundaryType.NON_CONFORMAL_CYCLIC.value,
                           BoundaryType.EMPTY.value,
                           BoundaryType.WEDGE.value):
                field[name] = None  # base class fills the constraint type
            else:
                # walls, velocity inlets, slip, etc.: zeroGradient
                field[name] = self._constructZeroGradient()
        return field
