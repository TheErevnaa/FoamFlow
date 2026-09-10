#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Transport and turbulence auxiliary field writers for OpenFOAM v13.

Fields implemented here:

  MuTilda      : Modified viscosity for Spalart-Allmaras compressible [1 -1 -1 0 0 0 0]
  MuTransport  : Dynamic viscosity auxiliary for particle/DPM flows   [1 -1 -1 0 0 0 0]
  Kt           : Laminar kinetic energy for kkLOmega                  [0 2 -2 0 0 0 0]
  BTensor      : Reynolds-stress tensor B (channel/DNS flows)         [0 2 -2 0 0 0 0]
  SigmaPhase   : Phase-pair surface tension sigma.<phase>             [1 0 -2 0 0 0 0]
"""

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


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
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructCalculated()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructCalculated()),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructCalculated()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructCalculated()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructCalculated()),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructCalculated()),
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
            return self._constructCalculated()
        return self._constructCyclicAMI()


class MuTilda(_TurbScalar):
    """
    Spalart-Allmaras modified viscosity for compressible flows.

    Written when turbulence model is SpalartAllmaras and flow is compressible.
    Dimensions: [1 -1 -1 0 0 0 0]
    """

    DIMENSIONS = '[1 -1 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo, initial_value: float = 1e-5):
        super().__init__(region, time, processorNo,
                         'muTilda', self.DIMENSIONS, initial_value)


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
        BoundaryType.SUBSONIC_INLET.value, BoundaryType.SUPERSONIC_INFLOW.value,
        BoundaryType.FAR_FIELD_RIEMANN.value,
        BoundaryType.WALL.value, BoundaryType.THERMO_COUPLED_WALL.value,
    })
    _KT_OUTLET = frozenset({
        BoundaryType.FLOW_RATE_OUTLET.value, BoundaryType.PRESSURE_OUTLET.value,
        BoundaryType.OUTFLOW.value, BoundaryType.EXHAUST_FAN.value,
        BoundaryType.OPEN_CHANNEL_OUTLET.value, BoundaryType.SUBSONIC_OUTFLOW.value,
        BoundaryType.SUPERSONIC_OUTFLOW.value, BoundaryType.FREE_STREAM.value,
    })

    def _constructBoundaryField(self):
        field = super()._constructBoundaryField()
        for bcid, name, type_ in self._region.boundaries:
            if type_ in self._KT_INLET_WALL:
                field[name] = self._constructFixedValue(self._initialValue)
            elif type_ in self._KT_OUTLET:
                field[name] = self._constructInletOutlet(self._initialValue)
        return field


class BTensor(BoundaryCondition):
    """
    Turbulence Reynolds-stress tensor field 'B' for channel/DNS-style flows.

    This is a volTensorField, not the lowercase 'b' combustion progress variable.
    Dimensions: [0 2 -2 0 0 0 0]
    """

    DIMENSIONS = '[0 2 -2 0 0 0 0]'
    ZERO_TENSOR = [0, 0, 0, 0, 0, 0, 0, 0, 0]

    def __init__(self, region, time, processorNo, initial_value=None):
        super().__init__(region, time, processorNo, 'B',
                         class_=DataClass.CLASS_VOL_TENSOR_FIELD)
        self._initialValue = initial_value or self.ZERO_TENSOR

    def build0(self):
        if not self._region.isFluid():
            return None
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = self._constructSymmetry()
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = self._constructWedge()
            elif type_ in (BoundaryType.CYCLIC.value,
                           BoundaryType.POROUS_JUMP.value,
                           BoundaryType.FAN.value):
                field[name] = self._constructCyclic()
            elif type_ == BoundaryType.CYCLIC_ACMI.value:
                field[name] = self._constructCyclicACMI()
            else:
                field[name] = self._constructZeroGradient()
        return field


class SigmaPhase(BoundaryCondition):
    """
    Phase-pair surface tension field sigma.<phase> for VOF surface-tension cases.

    Dimensions: [1 0 -2 0 0 0 0]

    Parameters
    ----------
    phase_name : str
        Phase material name (e.g. 'water', 'air').
    initial_value : float
        Surface tension value in SI units [N/m].
    """

    DIMENSIONS = '[1 0 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo, phase_name: str,
                 initial_value: float = 0.07):
        super().__init__(region, time, processorNo, f'sigma.{phase_name}')
        self._phase_name = phase_name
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
            if type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = self._constructSymmetry()
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = self._constructWedge()
            elif type_ in (BoundaryType.CYCLIC.value,
                           BoundaryType.POROUS_JUMP.value,
                           BoundaryType.FAN.value):
                field[name] = self._constructCyclic()
            elif type_ == BoundaryType.CYCLIC_ACMI.value:
                field[name] = self._constructCyclicACMI()
            else:
                field[name] = self._constructZeroGradient()
        return field
