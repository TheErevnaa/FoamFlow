#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Scalar(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, scalarID, fieldName):
        super().__init__(region, time, processorNo, fieldName)

        self._scalarID = scalarID
        self._initialValue = region.initialScalar(scalarID)

    def build0(self):
        self._data = None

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

            value = self._db.getValue(f'{xpath}/userDefinedScalars/scalar[scalarID="{self._scalarID}"]/value')
            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(value)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(value)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(value)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletScalar(xpath, value)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(value)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(value)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(value)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(value)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreeStream(value)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: None),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: None),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: None),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceScalar(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
                BoundaryType.WAVE.value:                (lambda: _waveScalar(self, xpath, value)),  # D9 GAP-V03-58
            }.get(type_, lambda: None)()

        return field

    def _constructPressureOutletScalar(self, xpath, value):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutlet(value)
        else:
            return self._constructZeroGradient()

    def _constructInterfaceScalar(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()


# D9 GAP-V03-58: a user scalar at a Wave patch is waveInletOutlet, one value above
# and one below the wave (waveInletOutletFvPatchField.H:27-50).
def _waveScalar(bc, xpath, value):
    from foamflow.openfoam.boundary_conditions import wave_inlet_outlet
    return wave_inlet_outlet.scalar_bc(bc._db, xpath, bc._scalarID, value)
