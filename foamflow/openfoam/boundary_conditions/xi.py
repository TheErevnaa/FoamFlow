#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition

import logging

logger = logging.getLogger(__name__)


class Xi(BoundaryCondition):
    """Flame wrinkling factor Xi (ratio St/Su)."""
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'Xi')
        # The flame variable's initial value. `1` is the physical default
        # (unwrinkled flame / fully unburnt), but a case can state its own --
        # XiFluid/1D starts at Xi 5 -- and it is authored through the
        # Initialization page's Additional Fields table, the generic mechanism
        # for a named scalar seed. Hardcoding 1 made that table silently
        # ineffective for this field.
        self._initialValue = '1'
        try:
            from foamflow.coredb.initialization_db import InitializationDB
            _seed = InitializationDB.getScalarFields(region.rname, None).get('Xi')
            if _seed is not None and str(_seed).strip():
                self._initialValue = str(_seed).strip()
        except Exception as exc:
            writer_fault('xi.__init__', exc); logger.debug('no Xi scalar seed; using the default', exc_info=True)

    def build0(self):
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }
        return self

    def _constructPressureOutlet(self, xpath):
        """Respect the patch's backflow switch, as every other scalar does.

        This used to return `inletOutlet` unconditionally, so an outlet the user
        set to extrapolate still pinned Xi on reverse flow -- XiFluid/1D's
        outlet is `zeroGradient` in the tutorial and could not be reproduced.
        """
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutlet(self._initialValue)
        return self._constructZeroGradient()

    def _constructBoundaryField(self):
        field = {}

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutlet(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(self._initialValue)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreeStream(self._initialValue)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceXi(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructInterfaceXi(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()
