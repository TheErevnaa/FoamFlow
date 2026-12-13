#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Transport and turbulence auxiliary field writers for OpenFOAM v13.

Fields implemented here:

  MuTransport  : Dynamic viscosity auxiliary for particle/DPM flows   [1 -1 -1 0 0 0 0]
  Kt           : Laminar kinetic energy for kkLOmega                  [0 2 -2 0 0 0 0]
"""

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class _TurbScalar(BoundaryCondition):
    """Shared base for turbulence/transport auxiliary scalar fields."""

    def __init__(self, region, time, processorNo, field_name: str,
                 dimensions: str, initial_value: float):
        super().__init__(region, time, processorNo, field_name)
        self._dimensions = dimensions
        self._initialValue = initial_value

    def build0(self):
        if not self._region.isFluid():
            return None
        self._data = {
            'dimensions': self._dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)
            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructCalculated()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructCalculated()), BoundaryType.PLENUM.value:      (lambda: self._constructCalculated()),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructCalculated()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructCalculated()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructCalculated()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructCalculated()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructCalculated()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterface(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()
        return field

    def _constructInterface(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructCalculated()
        return self._constructCyclicAMI()


class MuTransport(_TurbScalar):
    """
    Dynamic viscosity auxiliary field for particle/DPM dense flows.

    Written when spec.dpm_type == 'dense' or equivalent particle model.
    Dimensions: [1 -1 -1 0 0 0 0]
    """

    DIMENSIONS = '[1 -1 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = 1e-3):
        super().__init__(region, time, processorNo,
                         'mu', self.DIMENSIONS, initial_value)


class Kt(_TurbScalar):
    """
    Laminar kinetic energy 'kt' for kkLOmega turbulence model.

    Dimensions: [0 2 -2 0 0 0 0]
    """

    DIMENSIONS = '[0 2 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = 0.0):
        super().__init__(region, time, processorNo,
                         'kt', self.DIMENSIONS, initial_value)

    # kkLOmega convention (elipsekkLOmega tutorial): kt is fixedValue at inlets AND
    # walls and inletOutlet at outlets (not the generic calculated/zeroGradient the
    # base _TurbScalar uses). kt only exists for kkLOmega, so this is unconditional.
    _KT_INLET_WALL = frozenset({
        BoundaryType.VELOCITY_INLET.value, BoundaryType.FLOW_RATE_INLET.value,
        BoundaryType.PRESSURE_INLET.value, BoundaryType.INTAKE_FAN.value,
        BoundaryType.ABL_INLET.value, BoundaryType.OPEN_CHANNEL_INLET.value,
        BoundaryType.SUPERSONIC_INFLOW.value,
        BoundaryType.WALL.value, BoundaryType.THERMO_COUPLED_WALL.value,
    })
    _KT_OUTLET = frozenset({
        BoundaryType.FLOW_RATE_OUTLET.value, BoundaryType.PRESSURE_OUTLET.value,
        BoundaryType.OUTFLOW.value, BoundaryType.EXHAUST_FAN.value,
        BoundaryType.OPEN_CHANNEL_OUTLET.value, BoundaryType.SUBSONIC_OUTFLOW.value,
        BoundaryType.SUPERSONIC_OUTFLOW.value, BoundaryType.FREE_STREAM.value,
        BoundaryType.SUPERSONIC_FREESTREAM.value,
        BoundaryType.VELOCITY_OUTLET.value, BoundaryType.WAVE.value,  # FA-A22-1
    })

    def _constructBoundaryField(self):
        field = super()._constructBoundaryField()
        for bcid, name, type_ in self._region.boundaries:
            if type_ in self._KT_INLET_WALL:
                field[name] = self._constructFixedValue(self._initialValue)
            elif type_ in self._KT_OUTLET:
                field[name] = self._constructInletOutlet(self._initialValue)
        return field
