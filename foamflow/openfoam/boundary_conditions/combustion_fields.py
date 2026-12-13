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
  - walls/outlets → zeroGradient (pressure outlet: inletOutlet with Calculated Backflow, PF-18)
  - constraints  → empty / symmetry / wedge / cyclic
"""

import logging; from foamflow.openfoam.generation_report import writer_fault

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


logger = logging.getLogger(__name__)


def _additionalFieldSeed(region, field_name: str):
    """The domain-wide Additional Fields value for ``field_name``, or None."""
    try:
        from foamflow.coredb.initialization_db import InitializationDB
        _seed = InitializationDB.getScalarFields(region.rname, None).get(field_name)
    except Exception as exc:
        writer_fault('combustion_fields._additionalFieldSeed', exc); logger.debug('no %s scalar seed; using the default', field_name, exc_info=True)
        return None
    if _seed is None or not str(_seed).strip():
        return None
    return str(_seed).strip()


class _CombustionScalar(BoundaryCondition):
    """Shared base for dimensionless combustion scalar fields."""

    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, field_name: str,
                 initial_value: float = 0.0):
        super().__init__(region, time, processorNo, field_name)
        self._initialValue = initial_value
        # R2-fix2 I (GG-255): a domain-wide value from the Initialization
        # page's Additional Fields table seeds the field (kivaTest ft 0.0623),
        # as it already does for b and Xi (b.py, xi.py).
        _seed = _additionalFieldSeed(region, field_name)
        if _seed is not None:
            self._initialValue = _seed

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
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(self._initialValue)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(self._initialValue)),

                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(self._initialValue)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutlet(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(self._initialValue)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreeStream(self._initialValue)),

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


# PF-18 (GW.7): the pressure outlet follows its Calculated Backflow switch, as b (b.py) and the user scalars do. v13
# XiFluid/engine2Valve2D/0/{ft,fu} have inletOutlet 0 at the outlet and smallPoolFire2D/0/FSDomega too; the value that
# enters on reverse flow is the field's own initial value. egr is zeroGradient at that same outlet (0/egr), so it
# keeps zeroGradient whatever the switch says.
def _combustionPressureOutlet(self, xpath):
    if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
        return self._constructInletOutlet(self._initialValue)
    return self._constructZeroGradient()


_CombustionScalar._constructPressureOutlet = _combustionPressureOutlet
Egr._constructPressureOutlet = lambda self, xpath: self._constructZeroGradient()
