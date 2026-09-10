#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


logger = logging.getLogger(__name__)


class RadiationIDefault(BoundaryCondition):
    """Boundary condition writer for the IDefault field (fvDOM radiation model)."""

    DIMENSIONS = '[1 0 -3 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'IDefault')

        self._initialValue = 0

        from foamflow.coredb.models_db import ModelsDB
        self._solar_enabled = ModelsDB.getSolarLoadEnabled()
        self._solar_data = {}
        if self._solar_enabled:
            from foamflow.services.solar_load_service import SolarLoadService
            solar_params = ModelsDB.getSolarLoadParams()
            sun_vector = (0.0, 0.0, -1.0)
            if solar_params.get('sunMode') == 'dateTimeLocation':
                sun_vector, _, _ = SolarLoadService.calculate_sun_position(
                    solar_params.get('latitude', 0.0),
                    solar_params.get('longitude', 0.0),
                    solar_params.get('timezone', 0.0),
                    solar_params.get('date', '2026-06-01'),
                    solar_params.get('time', '12:00:00')
                )
            else:
                v_str = solar_params.get('sunVector', '(0 0 -1)').strip('()')
                try:
                    sun_vector = tuple(float(x) for x in v_str.split())
                except Exception:
                    logger.exception('Failed to parse solar-load sunVector %r; using default sun vector.', v_str)
                    sun_vector = (0.0, 0.0, -1.0)
            self._solar_data = SolarLoadService.map_solar_to_boundaries(
                self._region,
                'fvdom',
                sun_vector,
                solar_params.get('DNI', 800.0),
                solar_params.get('DHI', 100.0),
                solar_params.get('GHI', 0.0),
                solar_params.get('albedo', 0.2),
                solar_params.get('shadowingMethod', 'fastProjected')
            )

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
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructGreyDiffusiveRadiation(xpath)),
                BoundaryType.WALL.value:                (lambda: self._constructWallGreyDiffusiveRadiation(xpath, name)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructWallGreyDiffusiveRadiation(xpath, name)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceIDefault(xpath, name)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructGreyDiffusiveRadiation(self, xpath):
        return {
            'type': 'greyDiffusiveRadiation',
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', 1.0),
            'value': self._initialValueByTime()
        }

    def _constructWallGreyDiffusiveRadiation(self, xpath, name=None):
        emissivity = self._db.getValue(xpath + '/wall/radiation/wallEmissivity')
        res = {
            'type': 'greyDiffusiveRadiation',
            'emissivityMode': 'lookup',
            'emissivity': ('uniform', float(emissivity) if emissivity else 1.0),
            'value': self._initialValueByTime()
        }
        if self._solar_enabled and name and name in self._solar_data:
            q_ext = self._solar_data[name].get('qRadExt', 0.0)
            q_ext_dir = self._solar_data[name].get('qRadExtDir', 0.0)
            res['qRadExt'] = ('uniform', float(q_ext))
            res['qRadExtDir'] = ('uniform', float(q_ext_dir))
        return res

    def _constructInterfaceIDefault(self, xpath, name=None):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructWallGreyDiffusiveRadiation(xpath, name)
        else:
            return self._constructCyclicAMI()
