#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class V2(BoundaryCondition):
    DIMENSIONS = '[0 2 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'v2')

        k_val = region.initialK if region.initialK is not None else 1e-10
        self._initialValue = k_val * (2.0 / 3.0)

    def build0(self):
        self._data = None

        if not self._region.isFluid():
            return self

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }

        return self

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructInletOutlet(self._initialValue)), BoundaryType.PLENUM.value:      (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructZeroGradient()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructWallFF0894(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructV2WallFunction()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceV2(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructV2WallFunction(self):
        return {
            'type': 'v2WallFunction',
            'value': self._initialValueByTime()
        }

    def _constructInterfaceV2(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructV2WallFunction()
        else:
            return self._constructCyclicAMI()

    def _constructWallFF0894(self, xpath):
        # FF-0894: v2WallFunction casts nut to nutWallFunction (v13 nutw); a wall whose nut
        # is zeroGradient / calculated / slip (extrapolated, forceZeroGradientTurbulence,
        # frictionless) extrapolates here as k does.
        from foamflow.openfoam.boundary_conditions.wall_function_guard import unmodelled_wall_entry
        entry = unmodelled_wall_entry(self, xpath)
        return entry if entry is not None else self._constructV2WallFunction()
