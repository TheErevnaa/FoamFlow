# -*- coding: utf-8 -*-
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode; from foamflow.openfoam.generation_report import writer_fault
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition

class Su(BoundaryCondition):
    """Laminar flame speed Su (m/s)."""
    DIMENSIONS = '[0 1 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'Su')
        # Seed with the premixed-Xi laminar flame speed (constantSu, default 0.4).
        # Must be non-zero: the transport flame-wrinkling model's Gulder XiEq
        # divides by Su, so an initial 0 makes the first correct() divide by zero
        # and the solver aborts (FPE). The solver recomputes Su each step.
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        try:
            su = SpeciesCombustionModelDB.getPremixedXiParams().get('constantSu', 0.4)
        except Exception as exc:
            writer_fault('su.__init__', exc); su = 0.4
        self._initialValue = str(su)

    def build0(self):
        self._data = {
            'dimensions': self.DIMENSIONS,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField()
        }
        return self

    def _constructBoundaryField(self):
        field = {}
        v = self._initialValue

        for bcid, name, type_ in self._region.boundaries:
            xpath = BoundaryDB.getXPath(bcid)

            field[name] = {
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValue(v)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValue(v)),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutlet(v)),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValue(v)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValue(v)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructInletOutlet(v)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValue(v)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructFixedValue(v)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValue(v)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStream(v)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreeStream(v)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValue(v)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceSu(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructInterfaceSu(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()
