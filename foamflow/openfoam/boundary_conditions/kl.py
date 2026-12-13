#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Kl(BoundaryCondition):
    DIMENSIONS = '[0 2 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'kl')

        # kl (laminar kinetic energy) exists only for kkLOmega and starts at 0
        # everywhere (elipsekkLOmega tutorial: internalField 0; fixedValue 0 at
        # inlets/walls; inletOutlet 0 at outlets).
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
            # kkLOmega convention: kl is fixedValue 0 at inlets AND walls (it is a
            # near-wall/laminar quantity that starts at 0), inletOutlet 0 at outlets.
            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructInletOutlet(self._initialValue)),
                BoundaryType.WALL.value:                (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceKl(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructKlWallFunction(self, xpath):
        data = {
            'type': 'kLowReWallFunction',
            'value': self._initialValueByTime()
        }

        # FA-RF-006 / FA-RF3-9: no Cmu/kappa/E here; the v13 wall function reads them from
        # the patch's nutWallFunction (epsilonWallFunctionFvPatchScalarField.C:57-58,
        # kLowReWallFunctionFvPatchScalarField.C:99), where nut.py writes them.
        #
        # Cmu, kappa and E are members of nutWallFunctionFvPatchScalarField
        # (nutWallFunctionFvPatchScalarField.C:76-78). The k, epsilon, kl and R
        # wall functions call nutWallFunctionFvPatchScalarField::nutw(...) and use
        # the nut patch's coefficients; a Cmu/kappa/E entry in their own patch
        # dictionary is read by nothing. The values the user sets on the wall
        # are written once, on nut, by nut.py.
        # (Comment kept at the removed block's length so cited lines stay put.)
        #

        # MA-043: Ceps2, default 1.9 (kLowReWallFunctionFvPatchScalarField.C:46)
        if self._db.exists(xpath + '/wall/turbulence/kLowReCeps2'):
            ceps2 = float(self._db.getValue(xpath + '/wall/turbulence/kLowReCeps2'))
            if ceps2 != 1.9:
                data['Ceps2'] = ceps2

        return data

    def _constructInterfaceKl(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructKlWallFunction(xpath)
        else:
            return self._constructCyclicAMI()
