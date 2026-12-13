#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.boundary.turbulence import KOmegaSpecification
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode, ShearCondition
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition


class Omega(BoundaryCondition):
    DIMENSIONS = '[0 0 -1 0 0 0 0]'

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'omega')

        self._initialValue = region.initialOmega

    def build0(self):
        self._data = None

        if (TurbulenceModelsDB.getRASModel() in [TurbulenceModel.K_OMEGA, TurbulenceModel.TRANSITION_SST]
                and self._region.isFluid()):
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
                BoundaryType.PRESSURE_OUTLET.value:     (lambda: self._constructPressureOutletOmega(xpath)),
                BoundaryType.INTAKE_FAN.value:          (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.EXHAUST_FAN.value:         (lambda: self._constructZeroGradient()),
                BoundaryType.ABL_INLET.value:           (lambda: self._constructAtmBoundaryLayerInletOmega()),
                BoundaryType.OPEN_CHANNEL_INLET.value:  (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                # A wave patch is an inlet-outlet for turbulence, exactly as in
                # k and epsilon. v13's libwaves provides waveVelocity, waveAlpha
                # and waveInletOutlet only -- there is no omega-specific wave
                # patch field to select -- so mirroring k/epsilon is both the
                # correct treatment and the only one v13 supports. Without this
                # row a wave patch on a k-omega case fell through to the
                # dispatcher default and never got its inlet-outlet omega.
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
                BoundaryType.FREE_STREAM.value:         (lambda: self._constructFreeStreamOmega(xpath)),


                BoundaryType.SUBSONIC_OUTFLOW.value:    (lambda: self._constructZeroGradient()),
                BoundaryType.SUPERSONIC_INFLOW.value:   (lambda: self._constructInletOutletByModel(xpath, hardInflow=True)),
                BoundaryType.SUPERSONIC_FREESTREAM.value: (lambda: self._constructInletOutletByModel(xpath)),
                BoundaryType.SUPERSONIC_OUTFLOW.value:  (lambda: self._constructZeroGradient()),
                BoundaryType.WALL.value:                (lambda: self._constructWallOmega(xpath)),
                BoundaryType.THERMO_COUPLED_WALL.value: (lambda: self._constructNEXTOmegaBlendedWallFunction(xpath)),
                BoundaryType.SYMMETRY.value:            (lambda: self._constructSymmetry()),
                BoundaryType.INTERFACE.value:           (lambda: self._constructInterfaceOmega(xpath)),
                BoundaryType.POROUS_JUMP.value:         (lambda: self._constructCyclic()),
                BoundaryType.FAN.value:                 (lambda: self._constructCyclic()),
                BoundaryType.EMPTY.value:               (lambda: self._constructEmpty()),
                BoundaryType.CYCLIC.value:              (lambda: self._constructCyclic()),

                BoundaryType.NON_CONFORMAL_CYCLIC.value: (lambda: self._constructNonConformalCyclic()),
                BoundaryType.WEDGE.value:               (lambda: self._constructWedge()),
            }.get(type_, lambda: None)()

        return field

    def _constructInletOutletByModel(self, xpath, hardInflow=False, atOutlet=False):
        # A per-phase multiphaseEuler field at a hard-inflow patch takes the
        # explicit value as plain fixedValue (hydrofoil 0/omega.gas inlet); see
        # the matching note in k.py.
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
        # kkLOmega (elipsekkLOmega tutorial) uses a plain fixedValue omega at
        # INLETS. Not at an outlet: the same tutorial writes `inletOutlet` there,
        # and applying the inlet form to every patch overrode the outlet's own
        # backflow treatment — an explicit user choice — with a hardcoded one.
        if TurbulenceModelsDB.getModelKey() == 'kkLOmega' and not atOutlet:
            return self._constructFixedValue(self._initialValue)
        spec = self._db.getValue(xpath + '/turbulence/k-omega/specification')
        if spec == KOmegaSpecification.EXTRAPOLATED.value:
            return self._constructZeroGradient()
        if spec == KOmegaSpecification.K_AND_OMEGA.value:
            _ov = self._db.getValue(xpath + '/turbulence/k-omega/specificDissipationRate')
            return (self._constructFixedValue(_ov) if _phaseFixed
                    else self._constructInletOutlet(_ov))
        elif spec == KOmegaSpecification.SPATIAL_DISTRIBUTION.value:
            return self._constructExternalMappedScalar()
        elif spec == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletTDR(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio'), self._db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity'), xpath)  # FA-A05-1 (one line: citations)
        elif spec == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            return self._constructTurbulentMixingLength(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentLengthScale') if self._db.exists(xpath + '/turbulence/k-omega/turbulentLengthScale') else '0.01')  # FA-A11-1: optional leaf, schema default

    def _constructAtmBoundaryLayerInletOmega(self):
        # v13 src/atmosphericModels has atmBoundaryLayerInlet Velocity, K and
        # Epsilon only -- there is NO atmBoundaryLayerInletOmega anywhere in
        # v13, so writing it aborts the run at field read (FF-P006 F3). The
        # ABL dialog refuses a k-omega model; this guard stops a case authored
        # before that (or edited behind the dialog) from being written.
        raise ValueError(
            'ABL inlet: OpenFOAM v13 has no atmospheric boundary-layer inlet for omega '
            '(only Velocity, K and Epsilon). Use a k-epsilon turbulence model with the ABL inlet.')

    def _constructNEXTOmegaBlendedWallFunction(self, xpath):
        # v13 omegaWallFunction reads `blended` (default false) and `beta1`
        # (default 0.075) -- omegaWallFunctionFvPatchScalarField.C:214-215 -- MA-032.
        data = {
            'type': 'omegaWallFunction',
            'value': self._initialValueByTime()
        }

        # FA-RF-006: Cmu, kappa and E are not written on omega.
        # OpenFOAM 13 omegaWallFunctionFvPatchScalarField.C:60-61,79,92
        # reads them from the nut wall function (nutw.Cmu(), nutw.kappa(),
        # nutw.E()), so a copy here is never read. The nut writer keeps
        # them (nutWallFunctionFvPatchScalarField.C).
        #
        #
        #
        #
        #
        #
        #

        # MA-032: blended / beta1 are read at omegaWallFunctionFvPatchScalarField.C:214-215
        # (defaults false / 0.075); written only when the user moved them.
        if self._db.exists(xpath + '/wall/turbulence/omegaBlended') \
                and self._db.getBool(xpath + '/wall/turbulence/omegaBlended'):
            data['blended'] = 'true'
        if self._db.exists(xpath + '/wall/turbulence/omegaBeta1'):
            beta1 = float(self._db.getValue(xpath + '/wall/turbulence/omegaBeta1'))
            if beta1 != 0.075:
                data['beta1'] = beta1

        return data

    def _constructAtmOmegaWallFunction(self, xpath):
        # Foundation-13 has no 'atmOmegaWallFunction' (ESI-only). Fall back to the
        # stock omegaWallFunction for atmospheric walls.
        return self._constructNEXTOmegaBlendedWallFunction(xpath)

    def _constructPressureOutletOmega(self, xpath):
        bt = (self._db.getValue(xpath + '/pressureOutlet/backflowTurbulence')
              if self._db.exists(xpath + '/pressureOutlet/backflowTurbulence') else '')
        if bt == 'false':
            return self._constructZeroGradient()
        if bt == 'true':
            return self._constructInletOutletByModel(xpath, atOutlet=True)
        if self._db.getValue(xpath + '/pressureOutlet/calculatedBackflow') == 'true':
            return self._constructInletOutletByModel(xpath, atOutlet=True)
        else:
            return self._constructZeroGradient()

    def _constructFreeStreamOmega(self, xpath):
        spec = self._db.getValue(xpath + '/turbulence/k-omega/specification')
        # FF-P006 F1: see _constructFreeStreamEpsilon -- a spec with no branch
        # wrote `{type calculated;}` with no value, which v13 rejects.
        if spec == KOmegaSpecification.EXTRAPOLATED.value:
            return self._constructZeroGradient()
        if spec == KOmegaSpecification.SPATIAL_DISTRIBUTION.value:
            return self._constructExternalMappedScalar()
        if spec == KOmegaSpecification.K_AND_OMEGA.value:
            return self._constructFreeStream(
                float(self._db.getValue(xpath + '/turbulence/k-omega/specificDissipationRate')))
        elif spec == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            return self._constructViscosityRatioInletOutletTDR(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio'), self._db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity'), xpath)  # FA-A05-1 (one line: citations)
        elif spec == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            return self._constructTurbulentMixingLength(
                self._db.getValue(xpath + '/turbulence/k-omega/turbulentLengthScale') if self._db.exists(xpath + '/turbulence/k-omega/turbulentLengthScale') else '0.01')  # FA-A11-1: optional leaf, schema default

    def _constructWallOmega(self, xpath):
        if self._wallTurbulenceExtrapolated(xpath) or self._wallForcesZeroGradientTurbulence(xpath):  # FF-0894: nut zeroGradient/calculated
            return self._constructZeroGradient()
        # kkLOmega integrates to the wall and uses zeroGradient omega there
        # (elipsekkLOmega tutorial), not the high-Re omegaWallFunction.
        if TurbulenceModelsDB.getModelKey() == 'kkLOmega':
            return self._constructZeroGradient()
        # A frictionless (slip) wall has no wall shear — omega extrapolates
        # (zeroGradient), not the log-law omegaWallFunction (e.g. T3A above/top).
        # A slip wall that keeps its wall functions (porous bounding wall, CHT
        # interface -- GG-205) falls through to them, as k/epsilon/nut do.
        if (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value
                and not self._slipWallKeepsWallFunction(xpath)):
            if self._slipWallMirrorsTurbulence(xpath):
                return self._constructSlip()
            return self._constructZeroGradient()
        if self._isAtmosphericWall(xpath):
            return self._constructAtmOmegaWallFunction(xpath)
        elif (self._db.getValue(xpath + '/wall/velocity/shearCondition') == ShearCondition.NO_SLIP.value
              and float(self._db.getValue(xpath + '/wall/velocity/wallRoughness/height')) > 0):
            return self._constructOmegaWallFunction(xpath)
        else:
            return self._constructNEXTOmegaBlendedWallFunction(xpath)

    def _constructInterfaceOmega(self, xpath):
        spec = self._db.getValue(xpath + '/interface/mode')
        if spec == InterfaceMode.REGION_INTERFACE.value:
            return self._constructNEXTOmegaBlendedWallFunction(xpath)
        else:
            return self._constructCyclicAMI()

    def _constructOmegaWallFunction(self, xpath):
        # v13 omegaWallFunction reads `blended` / `beta1` (MA-032, see above).
        data = {
            'type': 'omegaWallFunction',
            'value': self._initialValueByTime()
        }

        # FA-RF-006: Cmu, kappa and E are not written on omega.
        # OpenFOAM 13 omegaWallFunctionFvPatchScalarField.C:60-61,79,92
        # reads them from the nut wall function (nutw.Cmu(), nutw.kappa(),
        # nutw.E()), so a copy here is never read. The nut writer keeps
        # them (nutWallFunctionFvPatchScalarField.C).
        #
        #
        #
        #
        #
        #
        #

        # MA-032: blended / beta1 are read at omegaWallFunctionFvPatchScalarField.C:214-215
        # (defaults false / 0.075); written only when the user moved them.
        if self._db.exists(xpath + '/wall/turbulence/omegaBlended') \
                and self._db.getBool(xpath + '/wall/turbulence/omegaBlended'):
            data['blended'] = 'true'
        if self._db.exists(xpath + '/wall/turbulence/omegaBeta1'):
            beta1 = float(self._db.getValue(xpath + '/wall/turbulence/omegaBeta1'))
            if beta1 != 0.075:
                data['beta1'] = beta1

        return data
