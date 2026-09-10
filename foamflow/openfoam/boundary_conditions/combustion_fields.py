#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Combustion-specific field writers for OpenFOAM v13.

Fields implemented here:
  - FSDomega  : Flame Surface Density combustion field (volScalarField)
  - Egr       : Exhaust gas residual (Xi profile field, volScalarField)
  - Ft        : Xi transport scalar (volScalarField)
  - Fu        : Xi unburnt fuel fraction (volScalarField)

Three of the four are dimensionless mass-fraction-like scalars:
[0 0 0 0 0 0 0]. FSDomega is not -- see its class. They use a simple boundary
strategy:
  - inlets     → fixedValue(initial_value)
  - walls/outlets → zeroGradient
  - constraints  → empty / symmetry / wedge / cyclic
"""

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class _CombustionScalar(BoundaryCondition):
    """Shared base for dimensionless combustion scalar fields."""

    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, field_name: str,
                 initial_value: float = 0.0):
        super().__init__(region, time, processorNo, field_name)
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
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(self._initialValue)),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterface(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()
        return field

    def _constructInterface(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()


class FSDomega(_CombustionScalar):
    """
    Flame Surface Density omega field for FSD combustion model.

    Written only when the FSD combustion model is selected.
    Dimensions: [1 -2 -1 0 0 0 0] -- flame area per unit volume carried as a
    mass rate, not a mass fraction.

    FF-0077. This inherited the family's dimensionless [0 0 0 0 0 0 0] and was
    documented as such. v13's own
    `multicomponentFluid/smallPoolFire2D/0/FSDomega` carries
    `dimensions [1 -2 -1 0 0 0 0]`, and with the dimensionless form the FSDomega
    equation aborts inside `checkMethod` with a [1 -3 -1] matrix against a
    [2 -5 -2] source -- a gap of exactly the [1 -2 -1] the field should have
    carried. The override is on this class and NOT on `_CombustionScalar`:
    `b`, `Xi`, `ft` and `fu` are correctly dimensionless, and widening the base
    would silently re-dimension all four.
    """

    DIMENSIONS = '[1 -2 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, 'FSDomega', initial_value)


class Egr(_CombustionScalar):
    """
    Exhaust gas residual fraction for Xi engine/stratified profiles.

    Dimensions: [0 0 0 0 0 0 0].
    """

    def __init__(self, region, time, processorNo, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, 'egr', initial_value)


class Ft(_CombustionScalar):
    """
    Xi transport scalar (fuel mixture fraction) for Xi engine/stratified profiles.

    Dimensions: [0 0 0 0 0 0 0].
    """

    def __init__(self, region, time, processorNo, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, 'ft', initial_value)


class Fu(_CombustionScalar):
    """
    Unburnt fuel fraction for Xi engine/stratified profiles.

    Dimensions: [0 0 0 0 0 0 0].
    """

    def __init__(self, region, time, processorNo, initial_value: float = 0.0):
        super().__init__(region, time, processorNo, 'fu', initial_value)
