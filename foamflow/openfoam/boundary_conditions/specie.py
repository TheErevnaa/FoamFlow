#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Specie(BoundaryCondition):
    DIMENSIONS = '[0 0 0 0 0 0 0]'

    def __init__(self, region, time, processorNo, mid, name):
        super().__init__(region, time, processorNo, name)

        self._region = region
        self._mid = mid
        self._name = name
        self._initialValue = region.initialSpecie(mid)

    def build0(self):
        self._data = None

        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }

        return self

    def _isCalculatedBalancingSpecie(self):
        """This specie is the balancing one AND the user asked for a calculated field.

        `mixture/primarySpecie` alone is NOT a usable proxy for "the solver does
        not solve this one": emitting `calculated` for it matched smallPoolFire
        2D/3D but broke nine other multicomponent cases (counterFlowFlame,
        verticalChannel, simplifiedSiwek...), whose tutorials prescribe real
        fixedValue BCs for exactly that specie — -6 rows against +29. Measured
        again over the whole corpus: of the 18 tutorials that name a
        `defaultSpecie`, only 3 leave its field calculated. So it is a per-case
        choice and it gets a control — the species dialog's "Write the balancing
        species as a calculated field" checkbox — not a derivation.
        """
        try:
            from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
            params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        except Exception:
            return False
        if not params.get('defaultSpeciesCalculated'):
            return False
        return str(params.get('defaultSpecies') or '') == str(self._name)

    def _constructBoundaryField(self):
        field = {}

        # A calculated balancing specie prescribes nothing on any REAL patch.
        # Constraint patches are excluded: empty/wedge/cyclic/symmetry are
        # properties of the mesh, not conditions the solver could calculate, and
        # the tutorials keep them (smallPoolFire2D 0/N2 still has
        # `frontAndBack { type empty; }` alongside calculated everywhere else).
        _calculatedSpecie = self._isCalculatedBalancingSpecie()
        _constraintTypes = {
            BoundaryType.SYMMETRY.value, BoundaryType.EMPTY.value,
            BoundaryType.WEDGE.value, BoundaryType.CYCLIC.value,
            BoundaryType.CYCLIC_ACMI.value, BoundaryType.NON_CONFORMAL_CYCLIC.value,
            BoundaryType.POROUS_JUMP.value, BoundaryType.FAN.value,
        }

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            if _calculatedSpecie and type_ not in _constraintTypes:
                field[name] = self._constructCalculated()
                continue

            value = self._db.getValue(
                f'{xpath}/species/mixture[mid="{self._region.mid}"]/specie[mid="{self._mid}"]/value')

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(value)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletSpecie(xpath, value)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(value)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(value)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(value)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(value)),
                BoundaryType.FAR_FIELD_RIEMANN.value:   (lambda: self._constructInletOutlet(value)),
                BoundaryType.SUBSONIC_INLET.value:      (lambda: self._constructFixedValue(value)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(value)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceSpecie(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.CYCLIC_ACMI.value:         (lambda: self._constructCyclicACMI()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructPressureOutletSpecie(self, xpath, value):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutlet(value)
        else:
            return self._constructZeroGradient()

    def _constructInterfaceSpecie(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()
