#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


class R(BoundaryCondition):
    DIMENSIONS = '[0 2 -2 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'R', DataClass.CLASS_VOL_SYMM_TENSOR_FIELD)

        # R is an independent field for a Reynolds-stress model, so an authored
        # initial value wins. Only when it is absent do we fall back to the
        # isotropic 2k/3 estimate derived from the initial turbulent kinetic energy.
        v = region.initialReynoldsStress
        if v is None:
            k_val = region.initialK if region.initialK is not None else 1e-10
            v = k_val * (2.0 / 3.0)
        self._initialValue = f'({v} 0 0 {v} 0 {v})'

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
                BoundaryType.WALL.value:                (lambda: self._constructKqRWallFunction(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructKqRWallFunction(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceR(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructKqRWallFunction(self, xpath):
        data = {
            'type': 'kqRWallFunction',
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

        return data

    def _constructInterfaceR(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructKqRWallFunction(xpath)
        else:
            return self._constructCyclicAMI()
