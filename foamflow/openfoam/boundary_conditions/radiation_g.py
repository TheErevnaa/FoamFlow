#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow.openfoam.boundary_conditions import gbcs_thermal


logger = logging.getLogger(__name__)


class RadiationG(BoundaryCondition):
    """Boundary condition writer for the G field (P1 radiation model)."""

    DIMENSIONS = '[1 0 -3 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'G')

        self._initialValue = 0

        # FA-A75-2: no solar part on G. MarshakRadiationFixedTemperature sets
        # the wall's reference to 4 sigma Trad^4 in place of its own emission
        # 4 sigma T^4 (MarshakRadiationFixedTemperatureFvPatchScalarField.C:142
        # vs MarshakRadiationFvPatchScalarField.C:141), so a Trad made from the
        # absorbed solar flux replaced the wall's emission instead of adding
        # heat. Every wall keeps MarshakRadiation; with P1 the solar load is
        # carried by the wall heat source on the T condition (solar_heat.py).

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
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.WAVE.value:                (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructMarshakRadiation(xpath)), BoundaryType.PLENUM.value:      (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructMarshakRadiation(xpath)),
                BoundaryType.WALL.value:                (lambda: self._constructWallMarshakRadiation(xpath, name)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructWallMarshakRadiation(xpath, name)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceG(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructMarshakRadiation(self, xpath):
        return gbcs_thermal.apply_solid_radiation({
            'type': 'MarshakRadiation',
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', 1.0),
            'value': self._initialValueByTime()
        }, self._db, xpath)

    def _constructWallMarshakRadiation(self, xpath, name=None):
        emissivity = self._db.getValue(xpath + '/wall/radiation/wallEmissivity')

        return gbcs_thermal.apply_solid_radiation({
            'type': 'MarshakRadiation',
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', float(emissivity)),
            'value': self._initialValueByTime()
        }, self._db, xpath)

    def _constructInterfaceG(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructWallMarshakRadiation(xpath)
        else:
            return self._constructCyclicAMI()
