# -*- coding: utf-8 -*-
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition

class Rho(BoundaryCondition):
    DIMENSIONS = '[1 -3 0 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'rho')
        self._initialValue = _writtenInitialDensity(region)  # FF-H1375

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
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructZeroGradient()),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructZeroGradient()), BoundaryType.PLENUM.value:      (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructZeroGradient()),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructZeroGradient()),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructZeroGradient()),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterface(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: self._constructZeroGradient())()
        return field

    def _constructInterface(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()


# FF-H1375 (R2T-B, 2026-11-27): 0/rho must be the density of the equation of state physicalProperties writes.
# isothermalFluid reads 0/rho READ_IF_PRESENT (applications/modules/isothermalFluid/isothermalFluid.C:103-114) and
# uses it as the old-time density of the first step; v13 ships no 0/rho in any compressible tutorial, the thermo
# then gives rho = psi*p. A compressible gas whose material density is Constant is written perfectGas
# (thermophysical_properties.region_density_specification, the T8-S2 D6 rule read by physical_properties
# _energyOffEosWord), but region.density (CoreDBReader.getDensity) follows the stored Constant spec: air came out
# 0/rho 1.225 while perfectGas gives p W/(R T) = 101325*28.966/(8314.46*300) = 1.177. The 4 % jump is a mass
# source in the first continuity step (continuity error 8e-3) and area6_numerics_x_solver-0025@s14 (backward,
# PISO mode, 0.5 ms steps) diverged in a sigFpe at step 16; with the consistent rho it runs.
def _writtenInitialDensity(region):
    rho = region.density
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader   # FF-0114: batch-resolving reader in the writer tree
        from foamflow.coredb.general_db import GeneralDB   # only isothermalFluid (compressible) writes 0/rho
        from foamflow.coredb.initialization_db import InitializationDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.base.material.material import DensitySpecification, UNIVERSAL_GAS_CONSTANT
        from foamflow.openfoam.constant.thermophysical_properties import region_density_specification
        db = CoreDBReader()
        mid = region.mid
        if _densitySpecIn(region.rname, db, mid) != DensitySpecification.PERFECT_GAS:  # MRMP lane Z
            return rho
        xpath = MaterialDB.getXPath(mid)
        try:
            mw = float(db.getValue(f'{xpath}/molecularWeight'))
        except (LookupError, ValueError, TypeError):
            mw = 18.0                       # the fallback physical_properties writes as molWeight
        p_abs = (float(db.getValue(InitializationDB.getXPath(region.rname) + '/initialValues/pressure'))
                 + float(db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure')))
        t0 = float(region.initialTemperature)
        if p_abs > 0 and t0 > 0:
            return p_abs * mw / (UNIVERSAL_GAS_CONSTANT * t0)   # perfectGasI.H:61 rho = p/(R T), R = RR/W
    except (LookupError, ValueError, TypeError, AttributeError):
        pass
    return rho


# MRMP lane Z (FF-0841): region_density_specification asks the region being written whether it is compressible
# (region_module.writing_region); a boundary writer runs outside the constant writers' building_region, so it
# names its region here. Appended so no cited line moves.
def _densitySpecIn(rname, db, mid):
    from foamflow.openfoam.constant.thermophysical_properties import region_density_specification
    from foamflow.openfoam.v13.region_module import building_region
    with building_region(rname):
        return region_density_specification(db, mid)
