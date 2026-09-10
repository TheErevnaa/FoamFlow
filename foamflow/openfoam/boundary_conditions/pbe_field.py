#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class PBEField(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, field_name: str, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, field_name)
        self._initialValue = initial_value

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
            if type_ in (BoundaryType.VELOCITY_INLET.value,
                         BoundaryType.FLOW_RATE_INLET.value,
                         BoundaryType.PRESSURE_INLET.value,
                         BoundaryType.INTAKE_FAN.value):
                field[name] = self._constructFixedValue(self._initialValue)
            elif type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = {'type': 'symmetry'}
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = {'type': 'wedge'}
            else:
                field[name] = self._constructZeroGradient()
        return field
