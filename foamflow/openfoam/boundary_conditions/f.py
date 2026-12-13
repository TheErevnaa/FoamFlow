#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class F(BoundaryCondition):
    DIMENSIONS = '[0 0 -1 0 0 0 0]'  # FA-A21-1: v2f.C:286-292 fEqn makes f 1/s

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'f')

        self._initialValue = 0.0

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
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructFWallFunction()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceF(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructFWallFunction(self):
        return {
            'type': 'fWallFunction',
            'value': self._initialValueByTime()
        }

    def _constructInterfaceF(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructFWallFunction()
        else:
            return self._constructCyclicAMI()

    def _constructWallFF0894(self, xpath):
        # FF-0894: fWallFunction casts nut to nutWallFunction (v13 nutw); a wall whose nut
        # is zeroGradient / calculated / slip (extrapolated, forceZeroGradientTurbulence,
        # frictionless) extrapolates here as k does.
        from foamflow.openfoam.boundary_conditions.wall_function_guard import unmodelled_wall_entry
        entry = unmodelled_wall_entry(self, xpath)
        return entry if entry is not None else self._constructFWallFunction()
