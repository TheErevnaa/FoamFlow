#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode, WallHeatTransferMode, ShearCondition
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Alphat(BoundaryCondition):
    DIMENSIONS = '[1 -1 -1  0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'alphat')

        self._initialValue = region.initialAlphat

    def build0(self):
        if TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR:
            return None

        if self._region.isFluid():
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
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructCalculated()),
                BoundaryType.FLOW_RATE_OUTLET.value:     (lambda: self._constructCalculated()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletAlphat(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructCalculated()),
                BoundaryType.EXHAUST_FAN.value:          (lambda: self._constructCalculated()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructCalculated()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructCalculated()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructCalculated()),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructCalculated()),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructCalculated()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructCalculated()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructCalculated()),
                BoundaryType.WALL.value:                (lambda: self._constructWallAlphat(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructCompressibleAlphatJayatillekeWallFunction()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceAlphat(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.NON_CONFORMAL_ERROR.value: (lambda: {'type': 'nonConformalError'}),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructCompressibleAlphatWallFunction(self):
        return {
            'type': 'compressible::alphatWallFunction',
            'Prt': TurbulenceModelsDB.getWallPrandtlNumber(),
            'value': self._initialValueByTime()
        }

    def _constructCompressibleAlphatJayatillekeWallFunction(self):
        return {
            'type': 'compressible::alphatJayatillekeWallFunction',
            'Prt': TurbulenceModelsDB.getWallPrandtlNumber(),
            'value': self._initialValueByTime()
        }

    def _constructPressureOutletAlphat(self, xpath):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructCalculated()
        else:
            return self._constructZeroGradient()

    def _constructWallAlphat(self, xpath):
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        # A granular (kineticTheory) phase has no thermal wall function either —
        # v13 writes "calculated" on alphat.<granular phase> walls (LBend).
        if self._isGranularPhase():
            return self._constructCalculated()
        # A frictionless (slip) wall has no thermal wall function — alphat is
        # solver-calculated there, matching the slip/free-stream convention.
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
                and not self._slipWallKeepsWallFunction(xpath)):
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructCalculated()
        if self._isAtmosphericWall(xpath):
            return self._constructCalculated()
        else:
            # An explicit per-wall wall-function choice governs the THERMAL wall
            # treatment too, not just nut. v13 uses the plain
            # compressible::alphatWallFunction in 30 of its 35 alphat tutorials
            # — including fixed-temperature walls (hotRadiationRoom's `box` is
            # T=500 yet still plain) — so "non-adiabatic implies Jayatilleke"
            # is not the convention. The default is left untouched; selecting
            # the standard wall function opts a wall into the common form.
            # The THERMAL choice wins when it is stated: nut and alphat forms
            # are picked independently across the corpus, so deriving one from
            # the other could only ever be right by coincidence.
            _twf = (self._db.getValue(xpath + '/wall/turbulence/thermalWallFunction')
                    if xpath and self._db.exists(
                        xpath + '/wall/turbulence/thermalWallFunction')
                    else 'auto')
            if _twf == 'standard':
                return self._constructCompressibleAlphatWallFunction()
            if _twf == 'jayatilleke':
                return self._constructCompressibleAlphatJayatillekeWallFunction()
            _wf = (self._db.getValue(xpath + '/wall/turbulence/wallFunction')
                   if xpath and self._db.exists(xpath + '/wall/turbulence/wallFunction')
                   else 'auto')
            if _wf in ('standard', 'nutk', 'wallFunction'):
                return self._constructCompressibleAlphatWallFunction()
            # ...and the reverse choice. Both forms are registered in OpenFOAM
            # 13 (verified in the sources) and the corpus uses both — 92
            # patches take the plain form, 14 take Jayatilleke — so which one
            # applies is a per-wall MODELLING choice, not a default. Without
            # this, a wall that needs the Jayatilleke P-function could only get
            # it by accident, via the adiabatic test below.
            if _wf in ('jayatilleke', 'alphatJayatilleke',
                       'JayatillekeWallFunction'):
                return self._constructCompressibleAlphatJayatillekeWallFunction()
            # The plain form is the default, whatever the heat transfer. This
            # used to read "adiabatic => plain, anything else => Jayatilleke",
            # which the comment above already said was not the convention and
            # which the corpus contradicts outright: of the wall patches whose T
            # is a fixed value, 23 take the plain alphatWallFunction and 4 take
            # Jayatilleke (iglooWithFridges, hotRoom, hotRadiationRoom). kivaTest
            # is one of the 23 and its three engine walls were a P0.
            # Jayatilleke is reached by asking for it — the Thermal Wall Function
            # control above — not by having a non-adiabatic wall.
            return self._constructCompressibleAlphatWallFunction()

    def _constructInterfaceAlphat(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructCompressibleAlphatJayatillekeWallFunction()
        else:
            return self._constructCyclicAMI()
