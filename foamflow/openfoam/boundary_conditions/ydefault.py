#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Ydefault field writer for OpenFOAM v13.

Ydefault is the residual/default species mass-fraction field used when a
mixture has named species but needs to account for a residual fraction.
It is written for multicomponentFluid and multiphaseEuler cases that use
species transport.

Dimensions: [0 0 0 0 0 0 0] (same as any species mass fraction).
"""

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Ydefault(BoundaryCondition):
    """Default / residual species mass-fraction field."""

    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, 'Ydefault')
        self._initialValue = initial_value

    def build0(self):
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutlet(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(self._initialValue)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreeStream(self._initialValue)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceYdefault(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructPressureOutlet(self, xpath):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutlet(self._initialValue)
        else:
            return self._constructZeroGradient()

    def _constructInterfaceYdefault(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()
