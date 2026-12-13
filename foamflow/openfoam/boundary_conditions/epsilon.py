#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.boundary.turbulence import KEpsilonSpecification
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode, ShearCondition
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Epsilon(BoundaryCondition):
    DIMENSIONS = '[0 2 -3 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'epsilon')

        self._initialValue = region.initialEpsilon

    def build0(self):
        self._data = None

        if TurbulenceModelsDB.getModel() == TurbulenceModel.K_EPSILON and self._region.isFluid():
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
                BoundaryType.VELOCITY_INLET.value:      (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.FLOW_RATE_INLET.value:     (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.VELOCITY_OUTLET.value:     (lambda: self._constructZeroGradient()),
                BoundaryType.FLOW_RATE_OUTLET.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.PRESSURE_INLET.value:      (lambda: self._constructInletOutletByModel(xpath)), BoundaryType.PLENUM.value:      (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletEpsilon(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructAtmBoundaryLayerInletEpsilon(name)),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.WAVE.value:                (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.OPEN_CHANNEL_OUTLET.value: (lambda: self._constructInletOutletByModel(xpath)),
                # An OUTFLOW patch clamps its MIXTURE turbulence to the interior
                # value on reverse flow rather than extrapolating, but a
                # PER-PHASE (Euler) field still extrapolates. Measured over
                # every tutorial whose patch FoamFlow types as `outflow`:
                # single-phase k/epsilon/omega are inletOutlet 10/10, per-phase
                # (k.water, epsilon.water) are zeroGradient 2/2. The hardcoded
                # extrapolation was right for the second group and wrong for the
                # first. (U on the same patches is genuinely mixed --
                # zeroGradient 8 vs inletOutlet 4 -- so it keeps its own control.)
                BoundaryType.OUTFLOW.value:             (lambda: self._constructZeroGradient() if self._isPhaseQualified()
                                                         else self._constructInletOutlet(self._initialValue)),
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStreamEpsilon(xpath)),


                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructWallEpsilon(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructNEXTEpsilonWallFunction(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceEpsilon(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructInletOutletByModel(self, xpath, hardInflow=False):
        # A per-phase multiphaseEuler field at a HARD-inflow patch (velocity /
        # flow-rate inlet, where the flux direction is imposed) takes the
        # explicit value as a plain fixedValue -- the v13 convention across
        # LBend, bubbleColumn(LES), aeratedStirredTankMRF, fluidisedBed and
        # hydrofoil. inletOutlet stays for the mixture field and for patches
        # whose flux may reverse (pressure inlet, far-field, open channel).
        # A hard-inflow patch takes the stated value as a plain fixedValue.
        #
        # This used to be narrowed to per-phase multiphaseEuler fields, on the
        # evidence of LBend / bubbleColumn / fluidisedBed. The convention is in
        # fact universal: across every OpenFOAM 13 tutorial that has a velocity
        # inlet, the turbulence field there is `fixedValue` 578 times and
        # `inletOutlet` ZERO times. It is also sound — a velocity inlet imposes
        # the flux direction, so the inletOutlet fallback it was guarding
        # against can never engage on such a patch.
        _phaseFixed = hardInflow
        spec = self._db.getValue(xpath + '/turbulence/k-epsilon/specification')
        if spec == KEpsilonSpecification.EXTRAPOLATED.value:
            return self._constructZeroGradient()
        if spec == KEpsilonSpecification.K_AND_EPSILON.value:
            _ev = self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentDissipationRate')
            return (self._constructFixedValue(_ev) if _phaseFixed
                    else self._constructInletOutlet(_ev))
        elif spec == KEpsilonSpecification.SPATIAL_DISTRIBUTION.value:
            return self._constructExternalMappedScalar()
        elif spec == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletTDR(
                self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentViscosityRatio'), self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity'), xpath)  # FA-A05-1 (one line: citations)
        elif spec == KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            return self._constructTurbulentMixingLength(
                self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentLengthScale') if self._db.exists(xpath + '/turbulence/k-epsilon/turbulentLengthScale') else '0.01')  # FA-A11-1: optional leaf, schema default

    def _constructAtmBoundaryLayerInletEpsilon(self, name=None):
        # Foundation v13 has only the stock atmBoundaryLayerInletEpsilon; the
        # NextFOAM 'pasquillAtmBoundaryLayerInletEpsilon' (Pasquill stability)
        # does not exist in v13.
        return self._constructAtmBoundaryLayerInlet('atmBoundaryLayerInletEpsilon', name)

    def _constructNEXTEpsilonWallFunction(self, xpath):
        if self._wallTurbulenceExtrapolated(xpath):
            return self._constructZeroGradient()
        wf = self._db.getValue(xpath + '/wall/turbulence/wallFunction') if self._db.exists(xpath + '/wall/turbulence/wallFunction') else 'auto'  # FF-0099: zeroGradient; v13 registers no epsilonLowReWallFunction
        if wf in ('resolved', 'lowRe'):
            return self._constructZeroGradient()

        data = {
            'type': 'epsilonWallFunction',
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

        # NOTE: Foundation v13 has no 'epsilonBlendedWallFunction' and no
        # 'realizableKEtwoLayer'/enhanced-wall variant; only plain
        # 'epsilonWallFunction' + 'realizableKE'. We therefore always emit the
        # stock 'epsilonWallFunction' regardless of near-wall-treatment setting.

        return data

    def _constructAtmEpsilonWallFunction(self, xpath):
        # Foundation-13 has no 'atmEpsilonWallFunction' (ESI-only). Fall back to
        # the stock epsilonWallFunction for atmospheric walls.
        return self._constructNEXTEpsilonWallFunction(xpath)

    def _constructWallEpsilon(self, xpath):
        # NCC remnant wall: no turbulence wall model, epsilon extrapolates.
        if self._wallForcesZeroGradientTurbulence(xpath):
            return self._constructZeroGradient()
        # A frictionless (slip) wall has no wall shear — epsilon extrapolates
        # (zeroGradient), not the log-law wall function.
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
                and not self._slipWallKeepsWallFunction(xpath)):
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructZeroGradient()
        if self._isAtmosphericWall(xpath):
            return self._constructAtmEpsilonWallFunction(xpath)
        else:
            return self._constructNEXTEpsilonWallFunction(xpath)

    def _constructPressureOutletEpsilon(self, xpath):
        bt = (self._db.getValue(xpath + '/pressureOutlet/backflowTurbulence')
              if self._db.exists(xpath + '/pressureOutlet/backflowTurbulence') else '')
        if bt == 'false':
            return self._constructZeroGradient()
        if bt == 'true':
            return self._constructInletOutletByModel(xpath)
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutletByModel(xpath)
        else:
            return self._constructZeroGradient()

    def _constructFreeStreamEpsilon(self, xpath):
        spec = self._db.getValue(xpath + '/turbulence/k-epsilon/specification')
        # FF-P006 F1: every specification the free-stream dialog offers must
        # yield a dictionary. Without these two branches the builder returned
        # None and the base class wrote `{type calculated;}` with no value,
        # which v13 rejects ("Essential entry 'value' missing").
        if spec == KEpsilonSpecification.EXTRAPOLATED.value:
            return self._constructZeroGradient()
        if spec == KEpsilonSpecification.SPATIAL_DISTRIBUTION.value:
            return self._constructExternalMappedScalar()
        if spec == KEpsilonSpecification.K_AND_EPSILON.value:
            return self._constructFreeStream(
                float(self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentDissipationRate')))
        elif spec == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletTDR(
                self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentViscosityRatio'), self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity'), xpath)  # FA-A05-1 (one line: citations)
        elif spec == KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            return self._constructTurbulentMixingLength(
                self._db.getValue(xpath + '/turbulence/k-epsilon/turbulentLengthScale') if self._db.exists(xpath + '/turbulence/k-epsilon/turbulentLengthScale') else '0.01')  # FA-A11-1: optional leaf, schema default

    def _constructInterfaceEpsilon(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructNEXTEpsilonWallFunction(xpath)
        else:
            return self._constructCyclicAMI()
