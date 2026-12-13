#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, SpalartAllmarasSpecification, InterfaceMode
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class NuTilda(BoundaryCondition):
    DIMENSIONS = '[0 2 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'nuTilda')

        # An explicitly authored nuTilda when the case states one, otherwise nut
        # (which is what this always used, and remains a serviceable stand-in
        # when nothing better is known).
        self._initialValue = getattr(region, 'initialNuTilda', None)
        if self._initialValue is None:
            self._initialValue = region.initialNut

    def build0(self):
        self._data = None

        if TurbulenceModelsDB.getRASModel() == TurbulenceModel.SPALART_ALLMARAS and self._region.isFluid():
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
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructFixedValueByModel(xpath)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructFixedValueByModel(xpath)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructFixedValueByModel(xpath)), BoundaryType.PLENUM.value:      (lambda: self._constructFixedValueByModel(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletNuTilda(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructFixedValueByModel(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._refuseAblInlet()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructFixedValueByModel(xpath)), BoundaryType.WAVE.value: (lambda: self._constructInletOutletByModel(xpath)),  # PF-10
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient()),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreestreamNuTilda(xpath)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructFreestreamNuTilda(xpath)),
                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructFixedValueByModel(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructFixedValue('0')),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructFixedValue('0')),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceNuTilda(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),
                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructFixedValueByModel(self, xpath):
        spec = self._db.getValue(xpath + '/turbulence/spalartAllmaras/specification')
        if spec == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value:
            return self._constructFixedValue(
                self._db.getValue(xpath + '/turbulence/spalartAllmaras/modifiedTurbulentViscosity'))
        elif spec == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletNuTilda(xpath)

    def _constructInletOutletByModel(self, xpath):
        spec = self._db.getValue(xpath + '/turbulence/spalartAllmaras/specification')
        if spec == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value:
            return self._constructInletOutlet(
                self._db.getValue(xpath + '/turbulence/spalartAllmaras/modifiedTurbulentViscosity'))
        elif spec == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletNuTilda(xpath)

    def _constructPressureOutletNuTilda(self, xpath):
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutletByModel(xpath)
        else:
            return self._constructZeroGradient()

    def _constructInterfaceNuTilda(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructZeroGradient()
        else:
            return self._constructCyclicAMI()

    def _constructFreestreamNuTilda(self, xpath):
        spec = self._db.getValue(xpath + '/turbulence/spalartAllmaras/specification')
        if spec == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value:
            return self._constructFreeStream(
                float(self._db.getValue(xpath + '/turbulence/spalartAllmaras/modifiedTurbulentViscosity')))
        elif spec == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletNuTilda(xpath)

    def _constructViscosityRatioInletOutletNuTilda(self, xpath):
        # OpenFOAM v13 (Foundation) has no viscosityRatioInletOutletNuTilda patch
        # type. The SA input is the *modified* turbulent viscosity ratio
        # nuTilda/ν, so nuTilda = ratio·ν exactly (no fv1 inversion needed).
        # Emit a stock-native inletOutlet with that value.
        from foamflow.openfoam.boundary_conditions.turbulence_inlet_values import nutilda_from_modified_ratio

        ratio = float(self._db.getValue(xpath + '/turbulence/spalartAllmaras/turbulentViscosityRatio'))
        nu = self._region.kinematicViscosity
        if nu is None:
            # Non-fluid or viscosity unavailable; fall back to the region's
            # initial nuTilda seed rather than emitting an invalid value.
            return self._constructInletOutlet(self._initialValue)

        return self._constructInletOutlet(nutilda_from_modified_ratio(ratio, nu))


# T8-S6 (A4-2): v13 src/atmosphericModels has atmBoundaryLayerInlet Velocity, K and Epsilon
# only, so no nuTilda can be written on an ABL inlet (the patch went out as a value-less
# calculated: "Essential entry 'value' missing"). The offer rule refuses the pair at the
# point of choice and at generation (services/setup_api/rules.boundary_type_refusal); this
# stops a case that reaches the writer anyway, as omega.py does for k-omega.
def _refuseAblInlet(self):
    from foamflow.services.setup_api.rules import ABL_TURBULENCE_REFUSAL
    raise ValueError(ABL_TURBULENCE_REFUSAL.format(model='Spalart-Allmaras', field='nuTilda'))


NuTilda._refuseAblInlet = _refuseAblInlet
